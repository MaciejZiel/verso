"""A container that lets a side panel slide in and out with the text beside it moving as one piece.

While the panel moves, Adw.OverlaySplitView gives its content a new width in every frame. Text would wrap
anew each time, and the preview, which draws in a process of its own, would lag behind and jump. Steady
gives its child the final width before the panel starts, waits until the new layout is really drawn, and
then moves a picture of the old layout and the new one together, tied to the edge of the panel. Where the
lines did not wrap differently the two lie exactly over each other, so all one sees is the text gliding.
"""

from typing import NamedTuple

from gi.repository import Adw, GLib, Graphene, Gsk, Gtk

READY_MS = 250  # the panel does not wait longer than this for the new layout
LIMIT_US = 900_000  # the panel has arrived by then; never keep a wrong width


class Part(NamedTuple):
    """A pane of the child in one of the two layouts: where it is and where its text starts, both in the child."""
    x: float
    width: float
    text: float
    y: float = 0
    height: float = 0


def content_width(split, sidebar):
    """The width Adw.OverlaySplitView gives its content with or without the sidebar, once that has finished moving."""
    width = split.get_width()
    if split.get_collapsed() or not sidebar:
        return width
    low, high = (Adw.LengthUnit.to_px(split.get_sidebar_width_unit(), size, split.get_settings())
                 for size in (split.get_min_sidebar_width(), split.get_max_sidebar_width()))
    low = max(low, split.get_sidebar().measure(Gtk.Orientation.HORIZONTAL, -1)[0])
    return width - int(max(low, min(high, width * split.get_sidebar_width_fraction())))


def place(old, new, old_width, new_width, width, rtl=False):
    """Where a pane is while the panel moves: (left, right, the start of its text), in a container that is `width`
    wide on the way from old_width to new_width. The edge away from the panel does not move."""
    share = 1.0 if new_width == old_width else max(0.0, min(1.0, (width - old_width) / (new_width - old_width)))

    def between(before, after):
        if rtl:
            return before + (after - before) * share
        return width + (before - old_width) + ((after - new_width) - (before - old_width)) * share

    return between(old.x, new.x), between(old.x + old.width, new.x + new.width), between(old.text, new.text)


def blend(share):
    """How much of the new layout shows: nothing at first and all of it well before the panel stops."""
    t = max(0.0, min(1.0, (share - 0.05) / 0.65))
    return t * t * (3 - 2 * t)


class Steady(Gtk.Widget):
    def __init__(self, child):
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.child = child
        child.set_parent(self)
        self._target = None  # from slide() to the end: a function giving the child's width once the panel has arrived
        self._begin = None  # moves the panel; None once it has been called
        self._panes = []  # [(widget, Part before, Part after), …]
        self._picture = None  # the old layout, as it was drawn
        self._capture = None  # called with that picture after the next frame
        self._old_width = 0
        self._serial = 0
        self._start = self._tick = self._timer = 0
        self.connect("unmap", lambda *_: self._finish())

    @property
    def held(self):
        return self._target is not None

    @property
    def waiting(self):
        """The panel is about to move, but has not started."""
        return self._begin is not None

    def settle(self):
        """Ends the motion now; a panel that was about to move does so."""
        self._finish()

    def slide(self, target, begin, panes, measure):
        """begin() makes the panel move; it is called once the child is laid out for its final width, target().
        panes: the visible panes of the child, a pane inside another one after it. measure(pane, width, done)
        calls done(x) with the start of the text in the pane, once the pane shows its text `width` pixels wide
        (None: as it is now)."""
        moving = self.held
        self._finish()  # calls the begin() of a slide that has not started
        if moving or not self.get_mapped() or not Adw.get_enable_animations(self) or abs(target() - self.get_width()) <= 1:
            begin()
            return
        self._serial += 1
        serial, self._begin, self._target = self._serial, begin, lambda: self._old_width
        self._old_width = self.get_width()
        self._timer = GLib.timeout_add(READY_MS, self._run, serial)
        self._collect(serial, measure, panes, None, lambda texts: self._lay_out(serial, target, measure, panes, texts))

    def _collect(self, serial, measure, panes, widths, done):
        """Measures all the panes, then done([start of the text, …])."""
        texts = {}

        def got(index, x):
            texts[index] = x
            if serial == self._serial and len(texts) == len(panes):
                done([texts[i] for i in range(len(panes))])

        for index, pane in enumerate(panes):
            measure(pane, widths[index] if widths else None, lambda x, index=index: got(index, x))

    def _part(self, pane, text):
        found, bounds = pane.compute_bounds(self.child)
        if not found:
            return Part(0, 0, 0)
        return Part(bounds.get_x(), bounds.get_width(), bounds.get_x() + text, bounds.get_y(), bounds.get_height())

    def _lay_out(self, serial, target, measure, panes, texts):
        if self._begin is None:
            return
        # Taken while a frame is drawn: at other times GTK leaves out widgets that wait to be laid out again,
        # and the picture of Gtk.WidgetPaintable is empty when the preview has just changed.
        self._capture = lambda picture: self._lay_out_new(serial, target, measure, panes, texts, picture)
        self.queue_draw()

    def _lay_out_new(self, serial, target, measure, panes, texts, picture):
        if serial != self._serial or self._begin is None:
            return
        before = [self._part(pane, text) for pane, text in zip(panes, texts)]
        self._picture = picture
        self._target = target
        self.do_size_allocate(self.get_width(), self.get_height(), -1)  # now, to know where the panes will be
        self.queue_allocate()
        # Until the new layout is measured its text is taken to start where the old one did.
        self._panes = [(pane, old, self._part(pane, old.text - old.x)) for pane, old in zip(panes, before)]
        self.queue_draw()

        def measured(texts):
            self._panes = [(pane, old, self._part(pane, text)) for (pane, old, _new), text in zip(self._panes, texts)]
            self._run(serial)

        self._collect(serial, measure, panes, [new.width for _pane, _old, new in self._panes], measured)

    def _run(self, serial):
        if serial == self._serial and self._begin is not None:
            self._stop_timer()
            begin, self._begin = self._begin, None
            begin()
            self._start = 0
            self._tick = self._tick or self.add_tick_callback(self._on_tick)
        return GLib.SOURCE_REMOVE

    def _on_tick(self, _widget, clock):
        now = clock.get_frame_time()
        self._start = self._start or now
        if now - self._start >= LIMIT_US or (now > self._start and self._target() == self.get_width()):
            self._tick = 0  # returning False removes the callback
            self._finish()
            return GLib.SOURCE_REMOVE
        self.queue_draw()
        return GLib.SOURCE_CONTINUE

    def _stop_timer(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _finish(self):
        self._serial += 1
        self._stop_timer()
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0
        self._target, self._panes, self._picture, self._capture = None, [], None, None
        begin, self._begin = self._begin, None
        if begin is not None:
            begin()
        self.queue_allocate()

    @property
    def _rtl(self):
        return self.get_direction() == Gtk.TextDirection.RTL

    def do_get_request_mode(self):
        return self.child.get_request_mode()

    def do_measure(self, orientation, for_size):
        return self.child.measure(orientation, for_size)

    def do_size_allocate(self, width, height, baseline):
        wanted = width
        if self._target is not None:
            wanted = max(self._target(), self.child.measure(Gtk.Orientation.HORIZONTAL, -1)[0])
        left = 0 if self._rtl else width - wanted  # the edge away from the panel stays in place
        self.child.allocate(wanted, height, baseline, Gsk.Transform().translate(Graphene.Point().init(left, 0)))

    def do_snapshot(self, snapshot):
        if not self._panes:
            if self._capture is None:
                self.snapshot_child(self.child, snapshot)
                return
            capture, self._capture = self._capture, None
            drawn = Gtk.Snapshot()
            self.snapshot_child(self.child, drawn)
            picture = drawn.to_node()
            if picture is not None:
                snapshot.append_node(picture)
            GLib.idle_add(capture, picture, priority=GLib.PRIORITY_HIGH)  # not while drawing
            return
        width, final = self.get_width(), self.child.get_width()
        shown = blend((width - self._old_width) / (final - self._old_width)) if final != self._old_width else 1.0
        base = 0 if self._rtl else width - final  # where the child is
        scale = self.get_scale_factor()
        if shown == 0:
            self.snapshot_child(self.child, snapshot)  # out of sight, but WebKit draws only what is asked for
        for _pane, old, new in self._panes:
            left, right, text = place(old, new, self._old_width, final, width, self._rtl)
            text = round(text * scale) / scale  # letters between two pixels would shimmer
            snapshot.push_clip(Graphene.Rect().init(left, new.y, right - left, new.height))
            if self._picture is not None:
                snapshot.push_clip(Graphene.Rect().init(text - (old.text - old.x), new.y, old.width, new.height))
                snapshot.save()
                snapshot.translate(Graphene.Point().init(text - old.text, 0))
                snapshot.append_node(self._picture)
                snapshot.restore()
                snapshot.pop()
            if shown > 0:
                # Over the old layout, not under it: beside the new one, which is moved too, the old one stays solid.
                snapshot.push_opacity(shown)
                snapshot.push_clip(Graphene.Rect().init(text - (new.text - new.x), new.y, new.width, new.height))
                snapshot.save()
                snapshot.translate(Graphene.Point().init(text - (base + new.text), 0))
                self.snapshot_child(self.child, snapshot)
                snapshot.restore()
                snapshot.pop()
                snapshot.pop()
            snapshot.pop()

    def do_dispose(self):
        self._stop_timer()
        if self.child is not None:
            self.child.unparent()
            self.child = None
        Gtk.Widget.do_dispose(self)
