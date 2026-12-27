"""Geometry and ownership rules for the PC window conversion."""
from collections.abc import Callable
from dataclasses import dataclass

from .frame_geometry import RENDER_SIZE

WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_POPUP = 0x80000000
WS_EX_WINDOWEDGE = 0x00000100
WS_EX_CLIENTEDGE = 0x00000200
WS_EX_DLGMODALFRAME = 0x00000001
WS_EX_STATICEDGE = 0x00020000


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    width: int
    height: int

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height

    def covers(self, other: "Rect") -> bool:
        return (
            self.left <= other.left and self.top <= other.top
            and self.left + self.width >= other.left + other.width
            and self.top + self.height >= other.top + other.height
        )


@dataclass(frozen=True)
class WindowState:
    style: int
    exstyle: int
    outer: Rect
    client: Rect
    monitor: Rect

    @property
    def has_caption(self) -> bool:
        return self.style & WS_CAPTION == WS_CAPTION


def fitted_rect(monitor: Rect) -> Rect:
    """Use the monitor origin but retain the native-size client rectangle."""
    return Rect(monitor.left, monitor.top, *RENDER_SIZE)


def can_convert_window(state: WindowState) -> bool:
    """Require at least one measured saturated monitor axis; the other may be clamped smaller."""
    outer_w, outer_h = state.outer.size
    client_w, client_h = state.client.size
    if not (
        state.has_caption and not state.style & WS_POPUP
        and state.monitor.covers(fitted_rect(state.monitor))
        and state.monitor.covers(state.outer) and state.outer.covers(state.client)
        and 0 < client_w <= min(outer_w, RENDER_SIZE[0])
        and 0 < client_h <= min(outer_h, RENDER_SIZE[1])
        and state.client.size != RENDER_SIZE
    ):
        return False
    requested = tuple(
        native + outer - client
        for native, outer, client in zip(RENDER_SIZE, state.outer.size, state.client.size, strict=True)
    )
    limited = tuple(min(needed, available)
                    for needed, available in zip(requested, state.monitor.size, strict=True))
    return all(actual <= limit for actual, limit in zip(state.outer.size, limited, strict=True)) and any(
        actual == available and needed > available and client < native
        for actual, needed, available, client, native in zip(
            state.outer.size, requested, state.monitor.size, state.client.size, RENDER_SIZE, strict=True
        )
    )


def remove_decorations(state: WindowState) -> tuple[int, int]:
    return (
        state.style & ~(WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX),
        state.exstyle & ~(WS_EX_WINDOWEDGE | WS_EX_CLIENTEDGE | WS_EX_DLGMODALFRAME | WS_EX_STATICEDGE),
    )


def stable_geometry(
    observe: Callable[[], WindowState],
    wait: Callable[[float], None],
    matches: Callable[[WindowState], bool],
    *,
    attempts: int,
) -> WindowState | None:
    """Do not accept a transient qualifying geometry while the game redraws."""
    previous = None
    for _ in range(attempts):
        wait(0.1)
        current = observe()
        if matches(current):
            if current == previous:
                return current
            previous = current
        else:
            previous = None
    return None


@dataclass(frozen=True)
class Binding:
    hwnd: int
    pid: int
    thread: int
    started: float
    client: str
    monitor: Rect
    display: str


@dataclass(frozen=True)
class Placement:
    flags: int
    show: int
    minimized: tuple[int, int]
    maximized: tuple[int, int]
    normal: tuple[int, int, int, int]


@dataclass(frozen=True)
class Recovery:
    owner: str
    marker: str
    binding: Binding
    placement: Placement
    style: int
    exstyle: int
    fitted_style: int | None = None
    fitted_exstyle: int | None = None
    phase: str = "adjusting"

    def accepts(self, binding: Binding, state: WindowState, *, marker_present: bool) -> bool:
        return (
            self.phase == "ready" and marker_present and self.binding == binding
            and state.style == self.fitted_style and state.exstyle == self.fitted_exstyle
            and state.monitor == binding.monitor
            and state.monitor.covers(fitted_rect(binding.monitor))
            and state.client == state.outer == fitted_rect(binding.monitor)
        )
