"""Focus mode (F11) and the writing aids that go with it: the text in a centred column, typewriter
scrolling, the text outside the current sentence or paragraph dimmed, and the word goal."""

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from .. import focus, settings

DIM_DELAY_MS = 40  # the dimmed text follows the cursor and the scrolling this much later

TYPEWRITER_MS = 120  # length of the typewriter scroll animation

DIM_ALPHA = 0.3  # opacity of the text outside the current sentence or paragraph


class FocusModeMixin:
    FOCUS_COLUMNS = 76  # width of the text column in focus mode, in characters

    def set_focus_mode(self, active):
        """Focus mode (F11): no status bar or outline, the text in a centred column."""
        if active == self._focus_mode:
            return
        self._focus_mode = active
        self._update_statusbar_visibility()
        self._update_outline()
        self.view.set_show_line_numbers(settings.get().get_boolean("show-line-numbers") and not active)  # far from a centred text
        adjustment = self.source_scroller.get_hadjustment()
        if active:
            # The horizontal adjustment changes when the view is resized or its font re-wraps the text:
            # the only moments the column needs recomputing (GTK 4 has no resize signal).
            self._focus_layout = None
            # Later, not while the view is validating its layout: new margins then abort GTK.
            self._focus_handler = adjustment.connect("changed", lambda *_: self._schedule_center_text())
            self._schedule_center_text()
        else:
            if self._focus_handler:
                adjustment.disconnect(self._focus_handler)
                self._focus_handler = 0
            self.view.set_left_margin(6)
            self.view.set_right_margin(12)
        self._update_extra_menu()
        self._schedule_dim()
        self.statusbar.update()  # the word goal shows in the corner in focus mode

    def _schedule_center_text(self):
        if not self._center_idle and not self._closed:
            self._center_idle = GLib.idle_add(self._center_text)

    def _center_text(self):
        self._center_idle = 0
        if not self._focus_mode:
            return
        view = self.view
        metrics = view.get_pango_context().get_metrics(None, None)
        layout = (view.get_width(), metrics.get_approximate_char_width())
        if layout == self._focus_layout or not layout[0]:
            return
        self._focus_layout = layout
        column = self.FOCUS_COLUMNS * layout[1] / Pango.SCALE
        margin = max(24, int((layout[0] - column) / 2))
        view.set_left_margin(margin)
        view.set_right_margin(margin)

    def _build_writing(self):
        """Typewriter scrolling (the cursor line stays in the middle) and, in focus mode, the text
        outside the current sentence or paragraph drawn dimmed."""
        self._typewriter_height = 0  # page height the typewriter margins were computed for
        self._typewriter_idle = 0
        self._margins_idle = 0
        self._center_idle = 0  # focus mode's side margins, recomputed after a resize
        self._typewriter_tick = 0
        self._typewriter_layout = None  # (page height, line height) the margins were computed for
        self._typewriter_from = self._typewriter_to = self._typewriter_start = 0
        self._dim_timer = 0
        self._dimmed = False  # the dim tag is on some text
        self._printing = 0  # source prints running: no dimmed text meanwhile
        self._dim_tag = self.buffer.create_tag(None)
        self.buffer.connect("notify::cursor-position", lambda *_: self._on_cursor_moved())
        vadjustment = self.source_scroller.get_vadjustment()
        vadjustment.connect("changed", lambda *_: self._schedule_typewriter_margins())
        vadjustment.connect("value-changed", lambda *_: self._schedule_dim())
        actions = Gio.SimpleActionGroup()
        for key in ("typewriter-scrolling", "focus-highlight"):
            actions.add_action(settings.get().create_action(key))
        self.insert_action_group("writing", actions)
        self._apply_typewriter()

    def _pointer_pressed(self):
        """A mouse button is down: a click or a drag moves the cursor, and scrolling under the
        pointer would select the wrong text."""
        native, seat = self.view.get_native(), self.view.get_display().get_default_seat()
        pointer = seat.get_pointer() if seat is not None else None
        if native is None or pointer is None or native.get_surface() is None:
            return False
        mask = native.get_surface().get_device_position(pointer)[3]
        return bool(mask & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON2_MASK | Gdk.ModifierType.BUTTON3_MASK))

    def _on_cursor_moved(self):
        self._schedule_dim()
        if self._typewriter_height and not self._loading and not self._typewriter_idle and not self._pointer_pressed():
            # After GtkTextView has laid out the new text (its validation runs at a higher priority).
            self._typewriter_idle = GLib.idle_add(self._center_cursor)

    def _apply_typewriter(self):
        self._typewriter_layout = None  # recompute the margins
        self._update_typewriter_margins()
        self._on_cursor_moved()

    def _schedule_typewriter_margins(self):
        # "changed" comes while the view is being allocated; new margins then would break its layout.
        if not self._margins_idle and not self._closed:
            self._margins_idle = GLib.idle_add(self._update_typewriter_margins)

    def _update_typewriter_margins(self):
        """With typewriter scrolling, half a page above the first line and below the last one,
        so either can reach the middle of the view."""
        self._margins_idle = 0
        page = int(self.source_scroller.get_vadjustment().get_page_size())
        height = page if settings.get().get_boolean("typewriter-scrolling") else 0
        metrics = self.view.get_pango_context().get_metrics(None, None)
        line = (metrics.get_ascent() + metrics.get_descent()) / Pango.SCALE
        if (height, line) == self._typewriter_layout:  # also changes with the font and the zoom
            return GLib.SOURCE_REMOVE
        self._typewriter_layout = (height, line)
        self._typewriter_height = height
        if height:
            margin = max(10, int((height - line) / 2))
            self.view.set_top_margin(margin)
            self.view.set_bottom_margin(margin)
            self._on_cursor_moved()  # the window was resized or went full screen
        else:
            self.view.set_top_margin(10)
            self.view.set_bottom_margin(120)
        return GLib.SOURCE_REMOVE

    def _center_cursor(self):
        self._typewriter_idle = 0
        view = self.view
        if not self._typewriter_height or not view.get_mapped():
            return GLib.SOURCE_REMOVE
        adjustment = self.source_scroller.get_vadjustment()
        rect = view.get_iter_location(self.buffer.get_iter_at_mark(self.buffer.get_insert()))
        _x, y = view.buffer_to_window_coords(Gtk.TextWindowType.TEXT, rect.x, rect.y)
        # Where the cursor line is now on screen, relative to an animation that may still be running.
        current = adjustment.get_value()
        target = current + y + rect.height / 2 - adjustment.get_page_size() / 2
        target = max(adjustment.get_lower(), min(target, adjustment.get_upper() - adjustment.get_page_size()))
        if self._typewriter_tick:
            target_now = self._typewriter_to
            if abs(target - target_now) < 1:
                return GLib.SOURCE_REMOVE
        elif abs(target - current) < 1:
            return GLib.SOURCE_REMOVE
        clock = view.get_frame_clock()
        if clock is None or not view.get_settings().get_property("gtk-enable-animations"):
            adjustment.set_value(target)
            return GLib.SOURCE_REMOVE
        self._typewriter_from, self._typewriter_to = current, target
        self._typewriter_start = clock.get_frame_time()
        if not self._typewriter_tick:
            self._typewriter_tick = view.add_tick_callback(self._typewriter_step)
        return GLib.SOURCE_REMOVE

    def _typewriter_step(self, _view, clock):
        progress = min(1.0, (clock.get_frame_time() - self._typewriter_start) / (TYPEWRITER_MS * 1000))
        eased = 1 - (1 - progress) ** 3
        self.source_scroller.get_vadjustment().set_value(
            self._typewriter_from + (self._typewriter_to - self._typewriter_from) * eased
        )
        if progress >= 1:
            self._typewriter_tick = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _dim_unit(self):
        unit = settings.get().get_string("focus-highlight")
        return unit if self._focus_mode and not self._printing and unit in ("sentence", "paragraph") else None

    def _schedule_dim(self):
        if not self._dim_timer and not self._closed and (self._dimmed or self._dim_unit()):
            self._dim_timer = GLib.timeout_add(DIM_DELAY_MS, self._update_dim)

    def _dim_color(self):
        """The scheme's text colour (or the view's), faded: readable as text in light and dark schemes alike."""
        scheme = self.buffer.get_style_scheme()
        style = scheme.get_style("text") if scheme is not None else None
        color = None
        if style is not None and style.props.foreground_set:
            color = Gdk.RGBA()
            color.parse(style.props.foreground)
        if color is None:
            color = self.view.get_color()
        color.alpha *= DIM_ALPHA
        return color

    def _update_dim(self):
        """Dims the visible text outside the current sentence or paragraph. Tags change neither the
        text, the modified flag nor the undo history; only the visible lines are tagged."""
        self._dim_timer = 0
        buffer = self.buffer
        if self._dimmed:
            buffer.remove_tag(self._dim_tag, *buffer.get_bounds())
            self._dimmed = False
        unit = self._dim_unit()
        if unit is None or self._loading:
            return GLib.SOURCE_REMOVE
        self._dimmed = True
        visible = self.view.get_visible_rect()
        top = self.view.get_iter_at_location(visible.x, visible.y)[1]
        bottom = self.view.get_iter_at_location(visible.x, visible.y + visible.height)[1]
        top.set_line_offset(0)
        if not bottom.ends_line():
            bottom.forward_to_line_end()
        color = self._dim_color()
        if not color.equal(self._dim_tag.props.foreground_rgba or Gdk.RGBA()):
            self._dim_tag.props.foreground_rgba = color
        # Above the highlighting tags of the language, which are made later and would win.
        top_priority = buffer.get_tag_table().get_size() - 1
        if self._dim_tag.get_priority() != top_priority:
            self._dim_tag.set_priority(top_priority)
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        if not top.compare(cursor) <= 0 <= bottom.compare(cursor):
            buffer.apply_tag(self._dim_tag, top, bottom)  # the cursor is off screen: nothing visible is current
            return GLib.SOURCE_REMOVE
        base = top.get_offset()
        # get_slice keeps one character per embedded object, so offsets match the buffer's.
        current = focus.current_range(buffer.get_slice(top, bottom, True), cursor.get_offset() - base, unit)
        if current is None:
            return GLib.SOURCE_REMOVE
        start, end = current
        buffer.apply_tag(self._dim_tag, top, buffer.get_iter_at_offset(base + start))
        buffer.apply_tag(self._dim_tag, buffer.get_iter_at_offset(base + end), bottom)
        return GLib.SOURCE_REMOVE

    def _stop_writing(self):
        for name in ("_typewriter_idle", "_margins_idle", "_center_idle", "_dim_timer"):
            if getattr(self, name):
                GLib.source_remove(getattr(self, name))
                setattr(self, name, 0)
        if self._typewriter_tick:
            self.view.remove_tick_callback(self._typewriter_tick)
            self._typewriter_tick = 0

    def set_word_goal(self, goal):
        """Word goal of this document (0: none); shown in the status bar and in focus mode."""
        goal = max(0, int(goal or 0))
        if goal == self.word_goal:
            return
        self.word_goal = goal
        self.statusbar.update()
        self.emit("state-changed")  # saved with the session
