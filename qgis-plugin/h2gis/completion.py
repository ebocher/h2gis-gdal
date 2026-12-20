"""
Completion of the SQL editor, by the context of the word typed:

- after FROM, JOIN, INTO, UPDATE, TABLE (and a comma in a FROM list): tables
- after NAME. : the columns of the table NAME (or of the table of the alias
  NAME, or the tables of the schema NAME)
- after CALL: the procedures (H2GIS ones and QGIS_ADD_LAYER...)
- after a name, a number or a ) : keywords (WHERE, JOIN, AND, ORDER BY...)
- at the start of a statement: the keywords that start one (SELECT, CREATE...)
- elsewhere (SELECT, WHERE, ON, a comma, an operator...): the columns of the
  tables of the statement first, then the functions

The list opens after 2 letters or a dot, and with Ctrl+Space. It is shown as
a list of the editor (not the APIs of QScintilla), its order kept.
"""

import re

from qgis.PyQt.Qsci import QsciScintilla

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


class Completer:
    """The completion of a QgsCodeEditorSQL, with the names of a database (core.schema_names)."""

    def __init__(self, editor, procedures=(), quote=None):
        self.editor = editor
        self.procedures = list(procedures)
        self.quote = quote or _quote  # a name for SQL: in quotes if H2 needs them
        self.names = None
        self.replace = None  # (line, start index) of the word replaced by the item chosen
        editor.setAutoCompletionSource(QsciScintilla.AcsNone)  # this list, not the APIs of QScintilla
        editor.SendScintilla(QsciScintilla.SCI_AUTOCSETSEPARATOR, ord(SEPARATOR))
        editor.SendScintilla(QsciScintilla.SCI_AUTOCSETIGNORECASE, True)
        editor.SendScintilla(QsciScintilla.SCI_AUTOCSETORDER, 2)  # SC_ORDER_CUSTOM: the order given
        editor.SCN_CHARADDED.connect(self._char_added)
        editor.userListActivated.connect(self._chosen)

    def set_names(self, names):
        self.names = names
        self.editor.setAutoCompletionSource(QsciScintilla.AcsNone)  # setFieldNames sets the APIs again

    # The word typed and its context

    def _before(self):
        """(text of the statement before the cursor, word typed, line, index of the word)."""
        editor = self.editor
        line, index = editor.getCursorPosition()
        current = editor.text(line)[:index]
        start = index
        while start > 0 and WORD.match(current[start - 1]):
            start -= 1
        if start > 0 and current[start - 1] == '"':  # a quoted name begun
            start -= 1
        word = current[start:index]
        lines = [editor.text(i) for i in range(line)]
        text = "".join(lines) + current[:start]
        whole = "".join(editor.text(i) for i in range(editor.lines()))
        begin, end = statement_at(whole, len(text))
        return blank_strings(text[begin:]), blank_strings(whole[begin:end]), word, line, start

    def candidates(self):
        """(word typed, line, index, [items]) for the cursor."""
        before, statement, word, line, start = self._before()
        words = tokens(before)
        names = self.names or {"tables": [], "columns": {}, "functions": []}
        tables = statement_tables(tokens(statement))
        if words and words[-1] == ".":  # NAME.
            qualifier = unquote(words[-2]) if len(words) > 1 else ""
            columns = names["columns"].get(tables.get(qualifier), [])
            if columns:  # a table or an alias of the statement
                items = columns
            elif any(schema == qualifier for schema, _ in names["tables"]):  # a schema: its tables
                items = sorted(table for schema, table in names["tables"] if schema == qualifier)
            else:
                items = self._all_columns(names)
            return word, line, start, [self.quote(item) for item in items]
        previous = words[-1].upper() if words else ""
        if not words:
            return word, line, start, STATEMENT_KEYWORDS
        if previous == "CALL":
            return word, line, start, self.procedures + names["functions"]
        clause = next((w.upper() for w in reversed(words) if w.upper() in CLAUSES), "")
        if previous in TABLE_WORDS or (previous == "," and clause == "FROM") \
                or (previous == "ON" and "INDEX" in (w.upper() for w in words)):
            return word, line, start, self._tables(names)
        if (words[-1][0].isalnum() or words[-1][0] in '_"$)') and previous not in KEYWORDS:
            # after a name, a number or ): the keywords, not the clauses the statement has already
            seen = {w.upper() for w in words}
            once = {"FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "OFFSET"}
            keywords = [k for k in CLAUSE_KEYWORDS if not (k in once and k.split()[0] in seen)]
            return word, line, start, keywords
        columns = []
        for schema_table in dict.fromkeys(tables.values()):
            columns += names["columns"].get(schema_table, [])
        if not columns:  # no table yet (SELECT before FROM): the columns of all the tables
            columns = self._all_columns(names)
        columns = [self.quote(c) for c in dict.fromkeys(columns)]
        return word, line, start, columns + names["functions"] + ["CASE", "DISTINCT", "NOT", "NULL", "EXISTS"]

    @staticmethod
    def _all_columns(names):
        """The columns of the tables of the database, not of its system tables."""
        return sorted({c for key, cols in names["columns"].items() if key not in SYSTEM_TABLES for c in cols})

    def _tables(self, names):
        out = []
        for schema, table in names["tables"]:
            name = self.quote(table)
            out.append(name if schema == "PUBLIC" else self.quote(schema) + "." + name)
        system = {self.quote(table) for _, table in SYSTEM_TABLES}
        return sorted(out, key=lambda t: (t in system, "." in t, t.strip('"').upper()))  # system tables last

    # The list

    def _char_added(self, char):
        char = chr(char) if isinstance(char, int) else char
        if char == ".":
            self.show(force=True)
        elif WORD.match(char) or char == '"':
            self.show()
        elif self.editor.isListActive():
            self.editor.cancelList()

    def show(self, force=False):
        """Show the items of the context starting with the word typed (2 letters at least, or forced)."""
        editor = self.editor
        if editor.isReadOnly():
            return
        word, line, start, items = self.candidates()
        typed = word.lstrip('"').upper()
        if not force and len(typed) < 2:
            if editor.isListActive():
                editor.cancelList()
            return
        matches = [item for item in dict.fromkeys(items) if item.lstrip('"').upper().startswith(typed)]
        if not matches or (len(matches) == 1 and matches[0].upper() == word.upper()):
            if editor.isListActive():
                editor.cancelList()
            return
        self.replace = (line, start)
        editor.SendScintilla(QsciScintilla.SCI_USERLISTSHOW, LIST_ID, SEPARATOR.join(matches).encode("utf-8"))

    def _chosen(self, list_id, text):
        if list_id != LIST_ID or self.replace is None:
            return
        editor = self.editor
        line, start = self.replace
        _, index = editor.getCursorPosition()
        editor.setSelection(line, start, line, index)
        editor.replaceSelectedText(text)
        self.replace = None


def _quote(name):
    """A name for SQL: as it is in capitals, else in double quotes."""
    if re.fullmatch(r"[A-Z_][A-Z0-9_]*", name) and name not in KEYWORDS:
        return name
    return '"' + name.replace('"', '""') + '"'
