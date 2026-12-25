"""Editing Markdown tables: Tab and Enter between cells and rows, the Table submenu, Insert Table and
Format Table (Ctrl+Shift+I)."""

import re
from functools import partial
from gettext import gettext as _

from gi.repository import Gdk, Gio, GLib, Gtk

from .. import mdedit, tables

# Where GtkTextBuffer ends a line (pango_find_paragraph_boundary): LF, CR, CR LF and U+2029.
_LINE_BREAK = re.compile("\r\n|[\n\r\u2029]")


def buffer_lines(buffer):
    """The buffer's lines without their line breaks, numbered as the buffer numbers them
    (str.split("\\n") would miss a lone CR or a paragraph separator and shift every later line)."""
    return _LINE_BREAK.split(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True))


class TablesMixin:
    def format_tables(self):
        buffer = self.buffer
        lines = buffer_lines(buffer)
        tables = mdedit.find_tables(lines)
        if not tables:
            self._toast(_("There is no table to format."))
            return
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        line, column = cursor.get_line(), cursor.get_line_offset()
        current = [(start, end) for start, end in tables if start <= line < end]
        cell = mdedit.cell_at(lines[line], column) if current else None  # the cursor stays in its cell
        changed = False
        buffer.begin_user_action()
        for start, end in reversed(current or tables):  # from the bottom, so earlier line numbers hold
            formatted = mdedit.format_table(lines[start:end])
            if formatted == lines[start:end]:
                continue
            changed = True
            _found, first = buffer.get_iter_at_line(start)
            _found, last = buffer.get_iter_at_line(end - 1)
            if not last.ends_line():
                last.forward_to_line_end()
            buffer.delete(first, last)
            buffer.insert(first, "\n".join(formatted))
        buffer.end_user_action()
        if changed:
            _found, it = buffer.get_iter_at_line(line)
            end = it.copy()
            if not end.ends_line():
                end.forward_to_line_end()
            text = buffer.get_text(it, end, True)
            it.set_line_offset(mdedit.column_of(text, *cell) if cell else min(column, len(text)))
            buffer.place_cursor(it)
        else:
            self._toast(_("Already formatted"))

    def _build_tables(self):
        """Table editing in Markdown: Tab and Shift+Tab between cells, Enter adds a row, and the
        Table submenu of the context menu (its items show only where they apply)."""
        self._snippet = None  # the last snippet pushed: while it runs, Tab is for its fields
        self.view.connect("push-snippet", lambda _view, snippet, _location: setattr(self, "_snippet", snippet))
        self._table_idle = 0
        self._table_actions = Gio.SimpleActionGroup()
        self._table_menu = Gio.Menu()
        section = None
        for name, label, edit in (*self._table_commands(), ("insert-table", _("Insert Table"), None)):
            action = Gio.SimpleAction(name=name, enabled=False)
            action.connect("activate", lambda *_a, edit=edit: self._edit_table(edit) if edit else self.insert_table())
            self._table_actions.add_action(action)
            if section is None or name in ("insert-column-left", "align-left", "insert-table"):
                section = Gio.Menu()
                self._table_menu.append_section(None, section)
            item = Gio.MenuItem.new(label, f"table.{name}")
            item.set_attribute_value("hidden-when", GLib.Variant.new_string("action-disabled"))
            section.append_item(item)
        self.view.insert_action_group("table", self._table_actions)
        self.buffer.connect("notify::cursor-position", lambda *_: self._schedule_table_actions())
        self.view.connect("notify::editable", lambda *_: self._schedule_table_actions())  # after loading
        # A right click acts on the cell under the pointer: the cursor goes there first.
        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._on_secondary_click)
        self.view.add_controller(click)

    def _table_commands(self):
        """(action name, label, edit) of the table commands; edit is a tables function."""
        return (
            ("insert-row-above", _("Insert Row Above"), partial(tables.insert_row, below=False)),
            ("insert-row-below", _("Insert Row Below"), partial(tables.insert_row, below=True)),
            ("delete-row", _("Delete Row"), tables.delete_row),
            ("insert-column-left", _("Insert Column Left"), partial(tables.insert_column, right=False)),
            ("insert-column-right", _("Insert Column Right"), partial(tables.insert_column, right=True)),
            ("delete-column", _("Delete Column"), tables.delete_column),
            ("align-left", _("Align Column Left"), partial(tables.align_column, align="left")),
            ("align-center", _("Align Column Center"), partial(tables.align_column, align="center")),
            ("align-right", _("Align Column Right"), partial(tables.align_column, align="right")),
        )

    def table_commands(self):
        """(label, callback) of the table commands that apply at the cursor, for the command palette:
        the row, column and alignment ones in a table, Insert Table elsewhere."""
        if not self._tables_editable() or self.mode == "preview":
            return []
        if self._table_at_cursor() is None:
            return [] if self._in_literal_block() else [(_("Insert Table"), self.insert_table)]
        return [(label, partial(self._edit_table, edit)) for _name, label, edit in self._table_commands()]

    def _tables_editable(self):
        return self.kind == "markdown" and not self._text_locked and self.view.get_editable()

    def _table_at_cursor(self):
        """(first line, table lines, row, cell, characters of the cell before the cursor) of the
        Markdown table the cursor is in, or None."""
        if not self._tables_editable():
            return None
        buffer = self.buffer
        insert = buffer.get_iter_at_mark(buffer.get_insert())
        start, end = insert.copy(), insert.copy()
        start.set_line_offset(0)
        if not end.ends_line():
            end.forward_to_line_end()
        if "|" not in buffer.get_text(start, end, True):
            return None  # every table line has one: no need to look at the whole document
        line = insert.get_line()
        lines = buffer_lines(buffer)
        for first, last in mdedit.find_tables(lines):
            if first <= line < last:
                cell, offset = mdedit.cell_at(lines[line], insert.get_line_offset())
                return first, lines[first:last], line - first, cell, offset
        return None

    def _replace_lines(self, first, last, new):
        """Lines first to last (exclusive) replaced by the new ones; with none, removed with their line break."""
        buffer = self.buffer
        _found, begin = buffer.get_iter_at_line(first)
        _found, finish = buffer.get_iter_at_line(last - 1)
        if not finish.ends_line():
            finish.forward_to_line_end()
        if not new:
            finish.forward_line()
        buffer.delete(begin, finish)
        if new:
            buffer.insert(begin, "\n".join(new))

    def _edit_table(self, edit, select=False, context=None):
        """Runs edit (a tables function) on the table at the cursor as one undo step and puts the cursor
        in the cell it returns; select: select that cell's text (Tab). False outside a table."""
        context = context or self._table_at_cursor()
        if context is None:
            return False
        first, lines, row, cell, offset = context
        new, (row_to, cell_to) = edit(lines, row, cell)
        buffer = self.buffer
        buffer.begin_user_action()
        if new != lines:
            self._replace_lines(first, first + len(lines), new)
        if new:
            text = new[row_to]
            start, end = tables.cell_range(text, cell_to)
            _found, it = buffer.get_iter_at_line(first + row_to)
            if select:
                bound = it.copy()
                it.set_line_offset(end)
                bound.set_line_offset(start)
                buffer.select_range(it, bound)
            else:
                # Still in the same cell (aligning a column): the cursor keeps its place in the text.
                same = (row_to, cell_to) == (row, cell) and offset and mdedit.split_row(text)[cell_to:cell_to + 1] \
                    == mdedit.split_row(lines[row])[cell:cell + 1]
                it.set_line_offset(mdedit.column_of(text, cell_to, offset) if same else start)
                buffer.place_cursor(it)
        else:
            _found, it = buffer.get_iter_at_line(first)
            buffer.place_cursor(it)
        buffer.end_user_action()
        self.view.scroll_mark_onscreen(buffer.get_insert())
        return True

    def _snippet_running(self):
        """A snippet's fields are still active (GtkSourceView lets go of its buffer when it ends)."""
        return self._snippet is not None and self._snippet.get_property("buffer") is not None

    def _table_tab(self, keyval, state):
        """Tab and Shift+Tab in a table: the next or previous cell, its text selected; Tab in the last
        cell adds a row. A snippet's fields and the completion list keep Tab. In a table a snippet's
        name before the cursor is just a cell's word (table, code, link): Ctrl+Space inserts snippets there."""
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if self._completion_shown() or self._snippet_running():
            return False
        buffer = self.buffer
        if buffer.get_has_selection():
            start, end = buffer.get_selection_bounds()
            if start.get_line() != end.get_line():
                return False  # several lines: Tab indents them
        step = -1 if keyval == Gdk.KEY_ISO_Left_Tab or state & Gdk.ModifierType.SHIFT_MASK else 1
        return self._edit_table(partial(tables.move, step=step), select=True)

    def _table_enter(self, state):
        """Enter in a table row adds a row below with the cursor in its first cell; on an empty last
        row it leaves the table (the row becomes an empty line), as Enter does in a list."""
        modifiers = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SHIFT_MASK
        if state & modifiers or self.buffer.get_has_selection() or self._snippet_running():
            return False
        context = self._table_at_cursor()
        if context is None:
            return False
        first, lines, row, _cell, _offset = context
        buffer = self.buffer
        insert = buffer.get_iter_at_mark(buffer.get_insert())
        text = lines[row]
        if row == 0 and insert.get_line_offset() <= len(text) - len(text.lstrip()):
            return False  # before the header: a plain new line moves the table down
        if row >= 2 and row == len(lines) - 1 and tables.is_empty_row(text):
            start = insert.copy()
            start.set_line_offset(0)
            end = start.copy()
            end.forward_to_line_end()
            buffer.begin_user_action()
            buffer.delete(start, end)
            buffer.end_user_action()
            return True
        return self._edit_table(lambda table, at, _cell: tables.insert_row(table, at, 0), context=context)

    def insert_table(self):
        """An empty table of three columns and two rows on the cursor's line, the cursor in its first cell."""
        if not self._tables_editable() or self._table_at_cursor() is not None or self._in_literal_block():
            return
        buffer = self.buffer
        line = buffer.get_iter_at_mark(buffer.get_insert()).get_line()
        lines = buffer_lines(buffer)
        new, header = tables.insertion(lines[line], lines[line - 1] if line else None,
                                       lines[line + 1] if line + 1 < len(lines) else None)
        buffer.begin_user_action()
        self._replace_lines(line, line + 1, new)
        _found, it = buffer.get_iter_at_line(line + header)
        it.set_line_offset(tables.cell_range(new[header], 0)[0])
        buffer.place_cursor(it)
        buffer.end_user_action()
        self.view.scroll_mark_onscreen(buffer.get_insert())

    def _schedule_table_actions(self):
        if self.kind == "markdown" and not self._table_idle:
            self._table_idle = GLib.idle_add(self._update_table_actions)

    def _update_table_actions(self, literal=False):
        """The Table submenu shows the row and column commands in a table and Insert Table elsewhere;
        literal: also hide Insert Table in code blocks (a whole-document scan, so only for a right click)."""
        self._table_idle = 0
        editable = self._tables_editable()
        inside = editable and self._table_at_cursor() is not None
        for name in self._table_actions.list_actions():
            action = self._table_actions.lookup_action(name)
            if name == "insert-table":
                action.set_enabled(editable and not inside and not (literal and self._in_literal_block()))
            else:
                action.set_enabled(inside)
        return False

    def _in_literal_block(self):
        """The cursor's line is in a fenced code block or the front matter."""
        line = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_line()
        return mdedit.literal_lines(buffer_lines(self.buffer))[line]

    def _on_secondary_click(self, _gesture, _presses, x, y):
        """A right click outside the selection puts the cursor where it is, so the Table submenu acts on that cell."""
        if self.kind != "markdown":
            return
        bx, by = self.view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        _found, it = self.view.get_iter_at_location(bx, by)
        buffer = self.buffer
        if buffer.get_has_selection():
            start, end = buffer.get_selection_bounds()
            if it.in_range(start, end):
                return  # Copy and Cut act on the selection
        buffer.place_cursor(it)
        self._update_table_actions(literal=True)
