"""
"Execute SQL" dialog of an H2GIS database, like the one of the databases of
the QGIS Browser: an SQL editor, the result as a table, and the result of a
query loaded as a layer.

This code is part of the H2GIS project, LGPL 3.0.
"""

import os
import time

from qgis.core import QgsProject, QgsSettings, QgsVectorLayer
from qgis.gui import QgsCodeEditorSQL
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon, QKeySequence
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QShortcut,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import core
from .i18n import tr

ICON = os.path.join(os.path.dirname(__file__), "icon.png")
LIMIT = 1000
LAST_SQL = "h2gis/lastSql"
MAX_TEXT = 200  # characters of a value shown in a cell (long geometries)


class SqlDialog(QDialog):
    def __init__(self, parent, connection, sql="", on_changed=None):
        super().__init__(parent)
        self.connection = connection
        self.on_changed = on_changed
        self.last_query = ""
        self.setWindowTitle(tr("Execute SQL — {name}").format(name=connection.name))
        self.setWindowIcon(QIcon(ICON))
        self.resize(900, 650)
        layout = QVBoxLayout(self)

        splitter = QSplitter(Qt.Vertical)
        top = QWidget()
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        self.editor = QgsCodeEditorSQL()
        self.editor.setText(sql or QgsSettings().value(LAST_SQL, ""))
        self._completion()
        top_layout.addWidget(self.editor)
        buttons = QHBoxLayout()
        self.execute_button = QPushButton(tr("Execute"))
        self.execute_button.setToolTip(tr("Execute the SQL statement (Ctrl+Return)"))
        self.execute_button.clicked.connect(self.execute)
        clear = QPushButton(tr("Clear"))
        clear.clicked.connect(self.editor.clear)
        self.status = QLabel()
        buttons.addWidget(self.execute_button)
        buttons.addWidget(clear)
        buttons.addWidget(self.status, 1)
        top_layout.addLayout(buttons)
        splitter.addWidget(top)

        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        splitter.addWidget(self.table)
        splitter.setSizes([250, 400])
        layout.addWidget(splitter, 1)

        load = QGroupBox(tr("Load as New Layer"))
        load_layout = QHBoxLayout(load)
        self.layer_name = QLineEdit("QueryLayer")
        self.load_button = QPushButton(tr("Load Layer"))
        self.load_button.setEnabled(False)
        self.load_button.clicked.connect(self.load_layer)
        load_layout.addWidget(QLabel(tr("Layer name")))
        load_layout.addWidget(self.layer_name, 1)
        load_layout.addWidget(self.load_button)
        layout.addWidget(load)

        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)

        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, activated=self.execute)
        self.editor.setFocus()

    def _completion(self):
        """Table and column names for the completion of the editor."""
        try:
            account = self.connection.account()
            tables = core.list_tables(self.connection.path, **account)
            names = [t for t, _ in tables]
            fields = []
            for table in names:
                columns = core.table_columns(self.connection.path, table, **account)
                fields += [n for n, *_ in columns["fields"]] + [n for n, *_ in columns["geometries"]]
            if hasattr(self.editor, "setTableNames"):
                self.editor.setTableNames(names)
            self.editor.setFieldNames(sorted(set(fields)))
        except core.H2GISError:
            pass

    def sql(self):
        """The selected text, or all the text of the editor."""
        return (self.editor.selectedText() or self.editor.text()).strip()

    def execute(self):
        sql = self.sql()
        if not sql:
            return
        QgsSettings().setValue(LAST_SQL, self.editor.text())
        QApplication.setOverrideCursor(Qt.WaitCursor)
        start = time.time()
        try:
            result = core.execute_sql(self.connection.path, sql, limit=LIMIT, **self.connection.account())
        except core.H2GISError as error:
            QApplication.restoreOverrideCursor()
            self._show_error(str(error))
            return
        QApplication.restoreOverrideCursor()
        elapsed = time.time() - start
        if result is None:
            self.table.clear()
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            self.status.setText(tr("Statement executed ({seconds} s)").format(seconds=f"{elapsed:.2f}"))
            self.status.setStyleSheet("")
            self.load_button.setEnabled(False)
            if self.on_changed is not None:
                self.on_changed()  # a table may have been created or deleted
            return
        self._show_rows(result)
        count = len(result["rows"])
        if result["more"]:
            text = tr("The first {count} rows ({seconds} s)").format(count=LIMIT, seconds=f"{elapsed:.2f}")
        elif count == 1:
            text = tr("1 row ({seconds} s)").format(seconds=f"{elapsed:.2f}")
        else:
            text = tr("{count} rows ({seconds} s)").format(count=count, seconds=f"{elapsed:.2f}")
        self.status.setText(text)
        self.status.setStyleSheet("")
        self.last_query = sql
        self.load_button.setEnabled(True)

    def _show_error(self, message):
        self.status.setText(tr("Error"))
        self.status.setStyleSheet("color: #c00;")
        self.table.clear()
        self.table.setColumnCount(1)
        self.table.setRowCount(1)
        self.table.setHorizontalHeaderLabels([tr("Error")])
        item = QTableWidgetItem(message)
        item.setToolTip(message)
        self.table.setItem(0, 0, item)
        self.table.resizeColumnsToContents()
        self.load_button.setEnabled(False)

    def _show_rows(self, result):
        self.table.clear()
        self.table.setColumnCount(len(result["columns"]))
        self.table.setHorizontalHeaderLabels(result["columns"])
        self.table.setRowCount(len(result["rows"]))
        for r, row in enumerate(result["rows"]):
            for c, value in enumerate(row):
                text = "NULL" if value is None else str(value)
                item = QTableWidgetItem(text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "…")
                if len(text) > MAX_TEXT:
                    item.setToolTip(text[:5000])
                if value is None:
                    item.setForeground(Qt.gray)
                elif isinstance(value, (int, float)):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()
        for c in range(self.table.columnCount()):
            self.table.setColumnWidth(c, min(self.table.columnWidth(c), 400))

    def load_layer(self):
        if not self.last_query:
            return
        uri = core.query_layer_uri(self.connection.path, self.last_query, **self.connection.account())
        name = self.layer_name.text().strip() or "QueryLayer"
        layer = QgsVectorLayer(uri, name, "ogr")
        if not layer.isValid():
            self._show_error(tr("The query cannot be loaded as a layer: {error}").format(error=layer.error().summary()))
            return
        QgsProject.instance().addMapLayer(layer)
        self.status.setText(tr("Layer {name} loaded ({count} features)").format(name=name, count=layer.featureCount()))
