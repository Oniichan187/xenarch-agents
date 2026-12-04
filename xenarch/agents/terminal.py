"""Windows Terminal layout builder for real Qwen Code sessions.

Uses only documented ``wt.exe`` subcommands: ``new-tab``, ``split-pane`` (-V/-H, -s size),
``move-focus`` and ``focus-tab`` with ``--title`` and ``-d``. Commands are separated by a
stand-alone ``;`` argument. Layouts (per tab, max 4 panes per tab; 5 is the one exception):

* 1 -> full window             * 2 -> two equal columns
* 3 -> one large left + two stacked right
* 4 -> 2x2 grid                * 5 -> 2x2 grid with the bottom-right cell split vertically
* >5 -> additional tabs of up to 4 panes each

Limitations: wt cannot resize or re-layout panes of an already open window from outside; adding
an agent to a running window opens it in a new tab. Pane sizes are fractions at creation time.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PaneSpec:
    title: str
    workdir: str
    command: list[str]


def _pane_args(p: PaneSpec) -> list[str]:
    return ["--title", p.title, "-d", p.workdir, *p.command]


def _tab(panes: list[PaneSpec]) -> list[str]:
    n = len(panes)
    a: list[str] = ["new-tab", *_pane_args(panes[0])]
    sep = [";"]
    if n == 1:
        return a
    if n == 2:
        return a + sep + ["split-pane", "-V", "-s", "0.5", *_pane_args(panes[1])]
    if n == 3:
        return (a + sep + ["split-pane", "-V", "-s", "0.4", *_pane_args(panes[1])]
                + sep + ["split-pane", "-H", "-s", "0.5", *_pane_args(panes[2])])
    if n == 4:
        return (a + sep + ["split-pane", "-V", "-s", "0.5", *_pane_args(panes[1])]
                + sep + ["split-pane", "-H", "-s", "0.5", *_pane_args(panes[3])]
                + sep + ["move-focus", "left"]
                + sep + ["split-pane", "-H", "-s", "0.5", *_pane_args(panes[2])])
    if n == 5:
        return (_tab(panes[:4]) + sep + ["move-focus", "right"]
                + sep + ["split-pane", "-V", "-s", "0.5", *_pane_args(panes[4])])
    raise ValueError("a single tab holds at most 5 panes")


def chunk_layout(count: int) -> list[int]:
    """Number of panes per tab for ``count`` agents."""
    if count <= 0:
        return []
    if count <= 5:
        return [count]
    out = []
    while count > 0:
        out.append(min(4, count))
        count -= out[-1]
    return out


def build_wt_args(panes: list[PaneSpec], window: str = "xenarch") -> list[str]:
    if not panes:
        raise ValueError("no panes")
    args: list[str] = ["-w", window]
    i = 0
    for k, size in enumerate(chunk_layout(len(panes))):
        if k:
            args.append(";")
        args += _tab(panes[i:i + size])
        i += size
    return args
