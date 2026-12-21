"""
Completion of the SQL editor, by the context of the word typed:

- after FROM, JOIN, INTO, UPDATE, TABLE (and a comma in a FROM list): tables
- after NAME. : the columns of the table NAME (or of the table of the alias
  NAME, or the tables of the schema NAME)
- after CALL: the procedures (H2GIS ones and QGIS_ADD_LAYER...), elsewhere
  the functions, not the procedures; nothing in
  their arguments (strings or NULL), in a string or in a comment
- after a name, a number or a ) : keywords (WHERE, JOIN, AND, ORDER BY...)
- at the start of a statement: the keywords that start one (SELECT, CREATE...)
- elsewhere (SELECT, WHERE, ON, a comma, an operator...): the columns of the
  tables of the statement first, then the functions

The list opens after 2 letters or a dot, and with Ctrl+Space. It is shown as
a list of the editor (not the APIs of QScintilla), its order kept, with the
icon of each item: table (spatial or not), schema, column by its type,
function, procedure.

After the ( of a function, and when the mouse rests on its name, a tip shows
its variants (types of the parameters, type returned) and its description,
read in INFORMATION_SCHEMA (REMARKS of H2GIS, in English): the description in
green, its first MAX_LINES lines, and the link Improve (behind an icon of the
web) to the Java class of the function on GitHub, where it can be improved.
"""

import re

from qgis.PyQt.Qsci import QsciScintilla
from qgis.PyQt.QtCore import QPoint, Qt, QTimer, QUrl
from qgis.PyQt.QtGui import QCursor, QDesktopServices
from qgis.PyQt.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout

from .i18n import tr

LIST_ID = 7
SEPARATOR = "\n"
WORD = re.compile(r'[A-Za-z0-9_$]')

STATEMENT_KEYWORDS = ["SELECT", "WITH", "INSERT INTO", "UPDATE", "DELETE FROM", "CREATE TABLE", "CREATE VIEW",
                      "CREATE INDEX", "CREATE SPATIAL INDEX", "CREATE SCHEMA", "DROP TABLE", "DROP VIEW",
                      "DROP INDEX", "DROP SCHEMA", "ALTER TABLE", "TRUNCATE TABLE", "CALL", "EXPLAIN", "VALUES",
                      "MERGE INTO", "COMMENT ON", "SET"]
CLAUSE_KEYWORDS = ["FROM", "WHERE", "AND", "OR", "NOT", "AS", "ON", "JOIN", "INNER JOIN", "LEFT JOIN", "RIGHT JOIN",
                   "FULL JOIN", "CROSS JOIN", "USING", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "OFFSET",
                   "UNION", "UNION ALL", "EXCEPT", "INTERSECT", "ASC", "DESC", "NULLS FIRST", "NULLS LAST",
                   "IS NULL", "IS NOT NULL", "IN", "BETWEEN", "LIKE", "ILIKE", "CASE", "WHEN", "THEN", "ELSE",
                   "END", "SET", "VALUES", "DISTINCT", "SELECT", "WINDOW", "OVER", "PARTITION BY", "FETCH",
                   "FOR UPDATE", "PRIMARY KEY", "REFERENCES", "DEFAULT", "CONSTRAINT", "CHECK", "UNIQUE",
                   "ADD COLUMN", "DROP COLUMN", "ALTER COLUMN", "RENAME TO", "IF EXISTS", "IF NOT EXISTS"]
# The words after which a table is named
TABLE_WORDS = {"FROM", "JOIN", "INTO", "UPDATE", "TABLE", "EXISTS", "VIEW", "TRUNCATE", "DESCRIBE", "MERGE"}
# The words that start a clause: the list of FROM is the one of FROM until another
CLAUSES = {"SELECT", "FROM", "JOIN", "WHERE", "GROUP", "ORDER", "HAVING", "SET", "VALUES", "ON", "LIMIT",
           "USING", "INTO", "UPDATE", "BY", "UNION", "EXCEPT", "INTERSECT", "WITH", "RETURNING", "WINDOW"}
KEYWORDS = {w for k in STATEMENT_KEYWORDS + CLAUSE_KEYWORDS for w in k.split()} | CLAUSES | {
    "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "OUTER", "NATURAL", "LATERAL", "IS", "NULL", "TRUE", "FALSE",
    "INDEX", "SPATIAL", "SCHEMA", "CREATE", "DROP", "ALTER", "INSERT", "DELETE", "CALL", "IF", "ALL", "ANY"}
SYSTEM_TABLES = {("PUBLIC", "SPATIAL_REF_SYS"), ("PUBLIC", "GEOMETRY_COLUMNS")}
TOKEN = re.compile(r'"(?:[^"]|"")*"?|[A-Za-z_$][A-Za-z0-9_$]*|\d+(?:\.\d+)?|\S')


def blank_strings(text):
    """The text with its strings and comments as spaces (same length): ; and words in them are not seen."""
    out, i, n = list(text), 0, len(text)
    while i < n:
        c = text[i]
        if c == "'":
            j = i + 1
            while j < n and not (text[j] == "'" and not (j + 1 < n and text[j + 1] == "'")):
                j += 2 if text[j] == "'" else 1
            for k in range(i, min(j + 1, n)):
                if out[k] != "\n":
                    out[k] = " "
            i = j + 1
        elif text.startswith("--", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
        elif c == '"':  # a quoted name: kept, ; in it skipped
            j = text.find('"', i + 1)
            i = n if j < 0 else j + 1
        else:
            i += 1
    return "".join(out)


def statement_at(text, position):
    """(start, end) of the statement of a position: ; in strings, names or comments not counted."""
    blank = blank_strings(text)
    start = blank.rfind(";", 0, position) + 1
    end = blank.find(";", position)
    return start, (len(text) if end < 0 else end)


def tokens(text):
    return TOKEN.findall(text)


def unquote(name):
    """The name of a table or a column as H2 has it: in capitals if not in quotes."""
    if len(name) >= 2 and name[0] == name[-1] == '"':
        return name[1:-1].replace('""', '"')
    if name.startswith('"'):
        return name[1:]
    return name.upper()


def _is_name(token):
    return token[0].isalpha() or token[0] in '_"$'


def statement_tables(words):
    """
    {name or alias: (schema, table)} of the tables named in a statement (after
    FROM and its commas, JOIN, UPDATE, INTO), from its tokens.
    """
    found, i, n = {}, 0, len(words)
    in_from = False  # in the list of tables of a FROM
    while i < n:
        word = words[i].upper()
        if word in ("FROM", "JOIN", "UPDATE", "INTO") or (word == "," and in_from):
            in_from = word in ("FROM", ",")
            j = i + 1
            if j < n and _is_name(words[j]) and (words[j].startswith('"') or words[j].upper() not in KEYWORDS):
                schema, table = "PUBLIC", unquote(words[j])
                if j + 2 < n and words[j + 1] == "." and _is_name(words[j + 2]):
                    schema, table = table, unquote(words[j + 2])
                    j += 2
                found[table] = (schema, table)
                if j + 1 < n and words[j + 1].upper() == "AS":
                    j += 1
                if j + 1 < n and _is_name(words[j + 1]) \
                        and (words[j + 1].startswith('"') or words[j + 1].upper() not in KEYWORDS):
                    found[unquote(words[j + 1])] = (schema, table)  # its alias
                    j += 1
                i = j + 1
                continue
        elif word in CLAUSES:
            in_from = False
        i += 1
    return found


# The kinds of the items of the list, and their icons (of the theme of QGIS)
KEYWORD, TABLE, SPATIAL_TABLE, SCHEMA, FUNCTION, PROCEDURE = 0, 1, 2, 3, 4, 5
TEXT, INTEGER, DECIMAL, DATE, DATETIME, BOOLEAN, GEOMETRY, BINARY, JSON = range(10, 19)
ICONS = {TABLE: "/mIconTableLayer.svg", SPATIAL_TABLE: "/mIconGeometryCollectionLayer.svg",
         SCHEMA: "/mIconDbSchema.svg", FUNCTION: "/mIconExpression.svg", PROCEDURE: "/processingAlgorithm.svg",
         TEXT: "/mIconFieldText.svg", INTEGER: "/mIconFieldInteger.svg", DECIMAL: "/mIconFieldFloat.svg",
         DATE: "/mIconFieldDate.svg", DATETIME: "/mIconFieldDateTime.svg", BOOLEAN: "/mIconFieldBool.svg",
         GEOMETRY: "/mIconFieldGeometry.svg", BINARY: "/mIconFieldBinary.svg", JSON: "/mIconFieldJson.svg"}
TYPE_SEPARATOR = "\x1e"  # between an item and the number of its icon, in the list of Scintilla


def column_kind(data_type):
    """The kind of a column, by its type of H2 (INFORMATION_SCHEMA.COLUMNS.DATA_TYPE)."""
    t = (data_type or "").upper()
    if t.startswith("GEOMETRY"):
        return GEOMETRY
    if t in ("INTEGER", "BIGINT", "SMALLINT", "TINYINT"):
        return INTEGER
    if t.startswith(("DOUBLE", "REAL", "DECFLOAT", "NUMERIC", "DECIMAL", "FLOAT")):
        return DECIMAL
    if t == "DATE":
        return DATE
    if t.startswith(("TIMESTAMP", "TIME")):
        return DATETIME
    if t == "BOOLEAN":
        return BOOLEAN
    if t.startswith(("BINARY", "VARBINARY", "BLOB")):
        return BINARY
    if t == "JSON":
        return JSON
    return TEXT


def in_string_or_comment(text):
    """True if the end of a text is in a string ('...') or a comment: no list there."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "'":
            j = i + 1
            while j < n and not (text[j] == "'" and not (j + 1 < n and text[j + 1] == "'")):
                j += 2 if text[j] == "'" else 1
            if j >= n:
                return True
            i = j + 1
        elif text.startswith("--", i):
            j = text.find("\n", i)
            if j < 0:
                return True
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                return True
            i = j + 2
        elif c == '"':
            j = text.find('"', i + 1)
            if j < 0:
                return False  # a quoted name begun: completed
            i = j + 1
        else:
            i += 1
    return False


class HelpTip(QFrame):
    """
    The help of a function, near the editor: its signatures, its description
    (green) and, behind an icon of the web, the link Improve to its source.
    """

    def __init__(self, editor):
        from qgis.core import QgsApplication

        super().__init__(editor, Qt.ToolTip)
        self.setFrameShape(QFrame.Box)
        self.setAutoFillBackground(True)
        self.setBackgroundRole(self.palette().ToolTipBase)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(6)
        font = editor.font()
        self.signatures = QLabel()
        self.signatures.setFont(font)
        self.signatures.setTextFormat(Qt.PlainText)
        self.description = QLabel()
        self.description.setFont(font)
        self.description.setTextFormat(Qt.PlainText)
        self.description.setStyleSheet("color: #2E7D32;")
        layout.addWidget(self.signatures)
        layout.addWidget(self.description)
        self.link_row = QHBoxLayout()
        self.link_row.setSpacing(4)
        size = QLabel().fontMetrics().height()
        self.icon = QLabel()
        self.icon.setPixmap(QgsApplication.getThemeIcon("/mIconWms.svg").pixmap(size, size))  # a globe
        self.link = QLabel()
        self.link.setTextFormat(Qt.RichText)
        self.link.linkActivated.connect(self._open)
        self.link_row.addWidget(self.icon)
        self.link_row.addWidget(self.link)
        self.link_row.addStretch(1)
        layout.addLayout(self.link_row)
        self.url = None
        self.opened = None  # called after a link is opened

    def set_help(self, signatures, description, url):
        self.signatures.setText("\n".join(signatures))
        self.description.setText(description)
        self.description.setVisible(bool(description))
        self.url = url
        self.icon.setVisible(bool(url))
        self.link.setVisible(bool(url))
        if url:
            self.link.setText('<a href="{}">{}</a>'.format(url.replace('"', "%22"), tr("Improve")))
            self.link.setToolTip(url)
        self.adjustSize()

    def show_near(self, top_left, line_height, above=False):
        """
        Below the line of top_left (global), or above it: if asked (the list of
        names goes below the line), or if the screen has not the room below.
        """
        screen = QApplication.screenAt(top_left) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        size = self.sizeHint()
        x = max(area.left(), min(top_left.x(), area.right() - size.width()))
        below = top_left.y() + line_height + 2
        over = top_left.y() - size.height() - 2
        fits_below = below + size.height() <= area.bottom()
        fits_above = over >= area.top()
        y = over if fits_above and (above or not fits_below) else below
        self.move(x, y)
        self.show()
        self.raise_()

    def _open(self, url):
        QDesktopServices.openUrl(QUrl(url))
        if self.opened is not None:
            self.opened()


class Completer:
    """The completion of a QgsCodeEditorSQL, with the names of a database (core.schema_names)."""

    def __init__(self, editor, procedures=None, quote=None):
        from qgis.core import QgsApplication

        self.editor = editor
        self.procedures = dict(procedures or {})  # {name: (signature, description)} of QGIS_...
        self.tip = None  # "call" or "dwell": the tip shown and why
        self.popup = HelpTip(editor)
        self.popup.opened = self._cancel_tip
        self.tip_place = None  # (line, index) of the ( of the tip of a call
        self.tip_timer = QTimer(editor)  # a tip of the mouse closed when the mouse is neither on its name nor on it
        self.tip_timer.setInterval(300)
        self.tip_timer.timeout.connect(self._check_dwell_tip)
        self.quote = quote or _quote  # a name for SQL: in quotes if H2 needs them
        self.names = None
        self.replace = None  # (line, start index) of the word replaced by the item chosen
        editor.setAutoCompletionSource(QsciScintilla.AcsNone)  # this list, not the APIs of QScintilla
        editor.SendScintilla(QsciScintilla.SCI_AUTOCSETSEPARATOR, ord(SEPARATOR))
        editor.SendScintilla(QsciScintilla.SCI_AUTOCSETTYPESEPARATOR, ord(TYPE_SEPARATOR))
        editor.SendScintilla(QsciScintilla.SCI_AUTOCSETIGNORECASE, True)
        editor.SendScintilla(QsciScintilla.SCI_AUTOCSETORDER, 2)  # SC_ORDER_CUSTOM: the order given
        size = max(16, editor.fontMetrics().height())
        for kind, icon in ICONS.items():
            editor.registerImage(kind, QgsApplication.getThemeIcon(icon).pixmap(size, size))
        editor.SCN_CHARADDED.connect(self._char_added)
        editor.userListActivated.connect(self._chosen)
        # The help of a function: after its ( and when the mouse rests on its name
        editor.SendScintilla(QsciScintilla.SCI_SETMOUSEDWELLTIME, 600)
        editor.SCN_DWELLSTART.connect(self._dwell_start)
        editor.SCN_DWELLEND.connect(self._dwell_end)
        editor.cursorPositionChanged.connect(self._cursor_moved)
        QApplication.instance().applicationStateChanged.connect(self._application_state)

    def set_names(self, names):
        self.names = names
        self.editor.setAutoCompletionSource(QsciScintilla.AcsNone)  # setFieldNames sets the APIs again

    # The word typed and its context

    def _before(self):
        """(raw text of the statement before the word, blanked text, blanked statement, word, line, index)."""
        editor = self.editor
        line, index = editor.getCursorPosition()
        current = editor.text(line)[:index]
        start = index
        while start > 0 and WORD.match(current[start - 1]):
            start -= 1
        if start > 0 and current[start - 1] == '"':  # a quoted name begun
            start -= 1
        word = current[start:index]
        text = "".join(editor.text(i) for i in range(line)) + current[:start]
        whole = "".join(editor.text(i) for i in range(editor.lines()))
        begin, end = statement_at(whole, len(text))
        raw = text[begin:]
        return raw, blank_strings(raw), blank_strings(whole[begin:end]), word, line, start

    def _column_items(self, keys):
        """(name, kind) of the columns of tables."""
        names = self.names
        out = {}
        for key in keys:
            for column in names["columns"].get(key, []):
                kind = column_kind(names.get("column_types", {}).get((key[0], key[1], column)))
                out.setdefault(self.quote(column), kind)
        return list(out.items())

    def _all_columns(self):
        """The columns of the tables of the database, not of its system tables, by name."""
        keys = [key for key in self.names["columns"] if key not in SYSTEM_TABLES]
        return sorted(self._column_items(keys), key=lambda item: item[0].strip('"').upper())

    def _routines(self, kind):
        """The names of the functions or of the procedures of the database."""
        routines = self.names.get("routines")
        if not routines:  # names without their kinds: all
            return list(self.names["functions"])
        return [name for name, routine in sorted(routines.items()) if routine["type"] == kind]

    def _tables(self):
        names, out = self.names, []
        spatial = {key for key in names["columns"] for column in names["columns"][key]
                   if column_kind(names.get("column_types", {}).get((key[0], key[1], column))) == GEOMETRY}
        system = set(SYSTEM_TABLES)
        for schema, table in names["tables"]:
            name = self.quote(table)
            if schema != "PUBLIC":
                name = self.quote(schema) + "." + name
            out.append((name, SPATIAL_TABLE if (schema, table) in spatial else TABLE, (schema, table) in system))
        out.sort(key=lambda t: (t[2], "." in t[0], t[0].strip('"').upper()))  # system tables last
        return [(name, kind) for name, kind, _ in out]

    def candidates(self):
        """(word typed, line, index, [(item, kind)]) for the cursor."""
        raw, before, statement, word, line, start = self._before()
        if in_string_or_comment(raw):
            return word, line, start, []
        words = tokens(before)
        if self.names is None:
            self.names = {"tables": [], "columns": {}, "column_types": {}, "functions": []}
        names = self.names
        if words and words[0].upper() == "CALL" and words.count("(") > words.count(")"):
            return word, line, start, []  # the arguments of a procedure: strings, NULL
        tables = statement_tables(tokens(statement))
        if words and words[-1] == ".":  # NAME.
            qualifier = unquote(words[-2]) if len(words) > 1 else ""
            key = tables.get(qualifier)
            if key and names["columns"].get(key):  # a table or an alias of the statement
                items = self._column_items([key])
            elif any(schema == qualifier for schema, _ in names["tables"]):  # a schema: its tables
                items = [(self.quote(t), TABLE) for t in sorted(t for s, t in names["tables"] if s == qualifier)]
            else:
                items = self._all_columns()
            return word, line, start, items
        previous = words[-1].upper() if words else ""
        if not words:
            return word, line, start, [(k, KEYWORD) for k in STATEMENT_KEYWORDS]
        if previous == "CALL":  # the procedures, not the functions
            items = [(p, PROCEDURE) for p in self.procedures] + [(f, PROCEDURE) for f in self._routines("PROCEDURE")]
            return word, line, start, items
        clause = next((w.upper() for w in reversed(words) if w.upper() in CLAUSES), "")
        if previous in TABLE_WORDS or (previous == "," and clause == "FROM") \
                or (previous == "ON" and "INDEX" in (w.upper() for w in words)):
            return word, line, start, self._tables()
        if (words[-1][0].isalnum() or words[-1][0] in '_"$)') and previous not in KEYWORDS:
            # after a name, a number or ): the keywords, not the clauses the statement has already
            seen = {w.upper() for w in words}
            once = {"FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "OFFSET"}
            return word, line, start, [(k, KEYWORD) for k in CLAUSE_KEYWORDS
                                       if not (k in once and k.split()[0] in seen)]
        columns = self._column_items(list(dict.fromkeys(tables.values())))
        if not columns:  # no table yet (SELECT before FROM): the columns of all the tables
            columns = self._all_columns()
        return word, line, start, columns + [(f, FUNCTION) for f in self._routines("FUNCTION")] + [
            (k, KEYWORD) for k in ("CASE", "DISTINCT", "NOT", "NULL", "EXISTS")]

    # The list

    def _char_added(self, char):
        char = chr(char) if isinstance(char, int) else char
        if char == "(":
            self.call_tip()
            return
        if char == ")" and self.tip == "call":
            self._cancel_tip()
            return
        if char == ".":
            self.show(force=True)
        elif WORD.match(char) or char == '"':
            self.show()
        elif self.editor.isListActive():
            self.editor.cancelList()

    def matches(self):
        """(line, start, [(item, kind)]) of the context starting with the word typed, and the word."""
        word, line, start, items = self.candidates()
        typed = word.lstrip('"').upper()
        seen, out = set(), []
        for item, kind in items:
            if item not in seen and item.lstrip('"').upper().startswith(typed):
                seen.add(item)
                out.append((item, kind))
        return word, line, start, out

    def show(self, force=False):
        """Show the items of the context starting with the word typed (2 letters at least, or forced)."""
        editor = self.editor
        if editor.isReadOnly():
            return
        word, line, start, matches = self.matches()
        # 2 letters to open the list; a list open (after a dot, a ( or Ctrl+Space) follows each letter
        if (not force and len(word.lstrip('"')) < 2 and not editor.isListActive()) or not matches \
                or (len(matches) == 1 and matches[0][0].upper() == word.upper()):
            if editor.isListActive():
                editor.cancelList()
            return
        self.replace = (line, start)
        if editor.isListActive():  # a list shown again: the one shown closed (else its window stays)
            editor.cancelList()
        text = SEPARATOR.join(item + (TYPE_SEPARATOR + str(kind) if kind in ICONS else "") for item, kind in matches)
        editor.SendScintilla(QsciScintilla.SCI_USERLISTSHOW, LIST_ID, text.encode("utf-8"))

    def _chosen(self, list_id, text):
        if list_id != LIST_ID or self.replace is None:
            return
        editor = self.editor
        line, start = self.replace
        _, index = editor.getCursorPosition()
        editor.setSelection(line, start, line, index)
        editor.replaceSelectedText(text)
        self.replace = None

    # The help of the functions

    def help(self, name):
        """
        ([signatures], description, url to improve it) of a function or a
        procedure of the database or QGIS_..., or None.
        """
        key = unquote(name)
        if key in self.procedures:
            signature, description = self.procedures[key]
            return [signature], cut(description), PLUGIN_SOURCE
        routine = (self.names or {}).get("routines", {}).get(key)
        if routine is None:
            return None
        lines = []
        for parameters, result in routine["signatures"][:MAX_SIGNATURES]:
            line = f"{key}({', '.join(parameters)})"
            lines.append(line + (f" \u2192 {result}" if result and routine["type"] == "FUNCTION" else ""))
        if len(routine["signatures"]) > MAX_SIGNATURES:
            lines.append("\u2026")
        return lines, cut(routine["remarks"]), source_url(routine.get("source"))

    def help_text(self, name):
        """The help of a function as a text, or None."""
        found = self.help(name)
        if not found:
            return None
        signatures, description, url = found
        return "\n".join(signatures) + ("\n\n" + description if description else "") + \
            ("\n\n" + tr("Improve") + f" <{url}>" if url else "")

    def tip_visible(self):
        return self.tip is not None and self.popup.isVisible()

    def call_tip(self):
        """After a (: the help of the function before it."""
        editor = self.editor
        line, index = editor.getCursorPosition()
        before = editor.text(line)[:index - 1].rstrip()
        match = re.search(r'("(?:[^"]|"")+"|[A-Za-z_$][A-Za-z0-9_$]*)$', before)
        if not match or self._in_string_or_comment(line, index - 1):
            return
        found = self.help(match.group(1))
        if found:
            # above the line: the list of the names for the arguments goes below it
            self._show_tip(editor.positionFromLineIndex(line, index), found, "call", above=True)
            self.tip_place = (line, index)
            self.show(force=True)

    def _show_tip(self, position, found, why, above=False):
        editor = self.editor
        x = editor.SendScintilla(QsciScintilla.SCI_POINTXFROMPOSITION, 0, position)
        y = editor.SendScintilla(QsciScintilla.SCI_POINTYFROMPOSITION, 0, position)
        line_height = editor.SendScintilla(QsciScintilla.SCI_TEXTHEIGHT, 0)
        self.popup.set_help(*found)
        self.popup.show_near(editor.viewport().mapToGlobal(QPoint(x, y)), line_height, above)
        self.tip = why

    def _cancel_tip(self):
        self.popup.hide()
        self.tip = self.tip_place = None
        self.tip_timer.stop()

    def _cursor_moved(self, line, index):
        # The help of a call closed when the cursor leaves its line or goes before its (
        if self.tip == "call" and self.tip_place and (line != self.tip_place[0] or index < self.tip_place[1]):
            self._cancel_tip()

    def _application_state(self, state):
        if state != Qt.ApplicationActive and self.tip is not None:
            self._cancel_tip()  # QGIS in the background: no tip over the other windows

    def _in_string_or_comment(self, line, index):
        editor = self.editor
        text = "".join(editor.text(i) for i in range(line)) + editor.text(line)[:index]
        whole = "".join(editor.text(i) for i in range(editor.lines()))
        begin, _ = statement_at(whole, len(text))
        return in_string_or_comment(text[begin:])

    def _dwell_start(self, position, x, y):
        """The mouse rests on a name: the help of the function, if it is one."""
        editor = self.editor
        if position < 0 or self.tip == "call" or editor.isListActive():
            return
        start = editor.SendScintilla(QsciScintilla.SCI_WORDSTARTPOSITION, position, True)
        end = editor.SendScintilla(QsciScintilla.SCI_WORDENDPOSITION, position, True)
        if end <= start:
            return
        line, index = editor.lineIndexFromPosition(start)
        _, last = editor.lineIndexFromPosition(end)
        word = editor.text(line)[index:last]
        if not word or self._in_string_or_comment(line, index):
            return
        found = self.help(word)
        if found:
            self._show_tip(start, found, "dwell")
            self.dwell_word = (start, end)

    def _dwell_end(self, position, x, y):
        # The mouse moves: the tip stays while the mouse goes to it (to click its link)
        if self.tip == "dwell":
            self.tip_timer.start()

    def _check_dwell_tip(self):
        if self.tip != "dwell":
            self.tip_timer.stop()
            return
        if self.popup.isVisible() and self.popup.frameGeometry().contains(QCursor.pos()):
            return  # on the tip (to click its link)
        editor = self.editor
        point = editor.viewport().mapFromGlobal(QCursor.pos())
        position = editor.SendScintilla(QsciScintilla.SCI_POSITIONFROMPOINTCLOSE, point.x(), point.y())
        start, end = getattr(self, "dwell_word", (0, 0))
        if not (start <= position <= end):
            self._cancel_tip()


MAX_LINES = 8  # of a description in a tip
H2GIS_SOURCE = "https://github.com/orbisgis/h2gis/blob/master/h2gis-functions/src/main/java/{path}.java"
PLUGIN_SOURCE = "https://github.com/orbisgis/h2gis-gdal/blob/main/qgis-plugin/h2gis/layers.py"


def cut(description):
    """A description in lines of WIDTH characters, MAX_LINES at most (… after)."""
    lines = wrap((description or "").strip()).split("\n")
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES] + ["\u2026"]
    return "\n".join(lines).strip()


def source_url(external_name):
    """The page of the Java class of a function of H2GIS (its EXTERNAL_NAME: class or class.method)."""
    if not external_name or not external_name.startswith("org.h2gis.functions."):
        return None
    parts = external_name.split(".")
    if parts[-2][:1].isupper():  # class.method
        parts = parts[:-1]
    return H2GIS_SOURCE.format(path="/".join(parts))


MAX_SIGNATURES = 4  # variants of a function shown
WIDTH = 90  # of the lines of a description


def wrap(text):
    """A description in lines of WIDTH characters at most, its lines kept."""
    import textwrap

    lines = []
    for paragraph in text.replace("\r", "").split("\n"):
        lines += textwrap.wrap(paragraph.strip(), WIDTH) or [""]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def _quote(name):
    """A name for SQL: as it is in capitals, else in double quotes."""
    if re.fullmatch(r"[A-Z_][A-Z0-9_]*", name) and name not in KEYWORDS:
        return name
    return '"' + name.replace('"', '""') + '"'
