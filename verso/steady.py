"""A container that lets a side panel slide in and out without laying out the text at every step.

While the panel moves, Adw.OverlaySplitView gives its content a new width in every frame. Text then
wraps anew each time, and the preview, which draws in a process of its own, lags behind. Steady gives
its child the final width at once, in its final place, and fades from a picture of the old layout.
"""

from gi.repository import Adw, Graphene, Gsk, Gtk

FADE_US = 110_000  # short: two layouts of a text over each other are hard on the eye
LIMIT_US = 700_000  # the panel has arrived by then; never keep a wrong width


class Steady(Gtk.Widget):
    def __init__(self, child):
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.child = child
        child.set_parent(self)
        self._width = None  # the child's width while the panel moves; None: follow the allocation
        self._old = None  # (picture, width, height) of the layout before
        self._opacity = 0.0
        self._start = 0
        self._tick = 0
        self.connect("unmap", lambda *_: self._finish())

    def hold(self, width):
        """Call before the panel starts to move; `width` is what the child has once it has arrived."""
        if not self.get_mapped() or width <= 0 or width == self.get_width() or not Adw.get_enable_animations(self):
            return
        picture = Gtk.WidgetPaintable.new(self).get_current_image()
        self._old = (picture, self.get_width(), self.get_height())
        self._width, self._opacity, self._start = width, 1.0, 0
        if not self._tick:
            self._tick = self.add_tick_callback(self._on_tick)
        self.queue_allocate()

    def _on_tick(self, _widget, clock):
        now = clock.get_frame_time()
        self._start = self._start or now
        passed = now - self._start
        self._opacity = (1 - min(1.0, passed / FADE_US)) ** 2
        if passed >= LIMIT_US or (passed >= FADE_US and self._width in (None, self.get_width())):
            self._tick = 0  # returning False removes the callback
            self._finish()
            return False
        self.queue_draw()
        return True

    def _finish(self):
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0
        self._width = self._old = None
        self.queue_allocate()

    def _left(self, width):
        """Where something this wide starts: the edge away from the panel stays in place."""
        return 0 if self.get_direction() == Gtk.TextDirection.RTL else self.get_width() - width

    def do_get_request_mode(self):
        return self.child.get_request_mode()

    def do_measure(self, orientation, for_size):
        return self.child.measure(orientation, for_size)

    def do_size_allocate(self, width, height, baseline):
        wanted = width
        if self._width is not None:
            wanted = max(self._width, self.child.measure(Gtk.Orientation.HORIZONTAL, -1)[0])
        self.child.allocate(wanted, height, baseline, Gsk.Transform().translate(Graphene.Point().init(self._left(wanted), 0)))

    def do_snapshot(self, snapshot):
        self.snapshot_child(self.child, snapshot)
        if self._old is not None and self._opacity > 0:
            picture, width, height = self._old
            snapshot.push_opacity(self._opacity)
            snapshot.save()
            snapshot.translate(Graphene.Point().init(self._left(width), 0))
            picture.snapshot(snapshot, width, height)
            snapshot.restore()
            snapshot.pop()

    def do_dispose(self):
        if self.child is not None:
            self.child.unparent()
            self.child = None
        Gtk.Widget.do_dispose(self)
