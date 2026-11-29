"""Sonar: every failure across the platform as it happens, and the whole story behind any one of them.

The first screen is a live feed. Counts per service sit on top (press 1–5 to show only that service), the failures below, newest first, and
for the highlighted one its full message, the step it broke at, and where it ran. ``enter`` opens its trace: the request, the jobs it
queued, the flows they ran step by step, the events and webhook deliveries, as a waterfall, with each part's error and detail.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from rich.console import Group
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Input, Static, Tree
from textual.widgets.tree import TreeNode

from .client import Backend, SonarError
from .format import (
    BRAND,
    SERVICE_STYLE,
    SERVICES,
    ago,
    bar,
    clock,
    duration,
    error_line,
    next_window,
    service_text,
    shorten,
    status_text,
    window_label,
)

#: How often the feed asks for new failures, and how often it reloads everything (counts, the repeating list).
POLL_SECONDS = 3.0
RELOAD_SECONDS = 30.0
#: Most failures kept in the feed.
KEEP = 500


class Tiles(Static):
    """One tile per service: how many failures in the window. A switched-off service is dim."""

    def show(self, counts: dict[str, int], shown: set[str]) -> None:
        line = Text()
        for number, service in enumerate(SERVICES, start=1):
            count = counts.get(service, 0)
            on_ = service in shown
            style = SERVICE_STYLE[service] if on_ else "grey42"
            line.append(f" {number} ", style="reverse " + ("bold" if on_ else "grey42"))
            line.append(f" {service.upper()} ", style=style)
            line.append(
                f"{count:>5} ", style=("bold red" if count and on_ else "bold") if on_ else "grey42"
            )
            line.append("   ")
        self.update(line)


class Detail(Static):
    """The highlighted failure, in full."""

    def show(self, item: dict[str, Any] | None) -> None:
        if item is None:
            self.update(Text("Nothing has failed in this window.", style="green"))
            return
        head = Text()
        head.append_text(service_text(item.get("service")))
        head.append(f"  {item.get('title') or ''}\n", style="bold")
        head.append(f"{item.get('kind') or 'Error'}\n", style="bold red")
        body = Text(str(item.get("message") or ""), style="white")
        facts = Text()
        for label, value in (
            ("step", item.get("step")),
            ("project", item.get("project")),
            ("environment", item.get("env")),
            ("when", f"{clock(item.get('at'))}  ({ago(item.get('at'))})"),
            ("took", duration(item.get("duration_ms"))),
            ("status", item.get("status")),
            ("trace", item.get("trace")),
        ):
            if value in (None, ""):
                continue
            facts.append(f"\n{label:<12}", style="grey62")
            facts.append(str(value), style="bold" if label in ("step", "trace") else "")
        hint = Text("\n\nenter  open the trace", style=f"italic {BRAND}")
        self.update(Group(head, body, facts, hint))


class Repeating(Static):
    """What fails most in the window: where to look first."""

    def show(self, groups: list[dict[str, Any]]) -> None:
        text = Text("Repeating most\n", style=f"bold {BRAND}")
        if not groups:
            text.append("nothing repeats", style="grey50")
        for group in groups[:8]:
            text.append(f"{group['count']:>6}× ", style="bold red")
            text.append(f"{group['service']:<6} ", style=SERVICE_STYLE.get(group["service"], ""))
            text.append(shorten(group["what"], 34), style="bold")
            text.append(
                f"  {shorten(group.get('project') or group.get('env'), 22)}\n", style="grey62"
            )
        self.update(text)


class Prompt(Input):
    """The one line at the bottom for searching, filtering by project and opening a trace by id."""


class FeedScreen(Screen):
    BINDINGS = [
        Binding("enter", "open_trace", "Trace", priority=False),
        Binding("slash", "ask('search')", "Search"),
        Binding("p", "ask('project')", "Project"),
        Binding("t", "ask('trace')", "Trace by id"),
        Binding("w", "window", "Window"),
        Binding("space", "pause", "Pause"),
        Binding("r", "reload", "Reload"),
        Binding("c", "clear", "Clear filters"),
        Binding("1", "only('api')", "API", show=False),
        Binding("2", "only('jobs')", "Jobs", show=False),
        Binding("3", "only('flows')", "Flows", show=False),
        Binding("4", "only('webhooks')", "Webhooks", show=False),
        Binding("5", "only('mail')", "Mail", show=False),
        Binding("0", "only('')", "All services", show=False),
        Binding("escape", "cancel", "Cancel", show=False),
        Binding("q", "app.quit", "Quit"),
    ]

    def __init__(self, backend: Backend, *, minutes: int, project: str | None) -> None:
        super().__init__()
        self.backend = backend
        self.minutes = minutes
        self.project = project
        self.query_text: str | None = None
        self.shown: set[str] = set(SERVICES)
        self.items: list[dict[str, Any]] = []
        self.counts: dict[str, int] = {}
        self.live = True
        self.asking: str | None = None
        self.last_error: str | None = None
        self.loaded_at: datetime | None = None

    def compose(self) -> ComposeResult:
        yield Static(id="bar")
        yield Tiles(id="tiles")
        with Horizontal(id="body"):
            yield DataTable(id="feed", cursor_type="row", zebra_stripes=True)
            with Vertical(id="side"):
                with VerticalScroll(id="detail-box"):
                    yield Detail(id="detail")
                yield Repeating(id="repeating")
        yield Prompt(id="prompt", classes="hidden")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#feed", DataTable)
        table.add_column("when", width=9, key="when")
        table.add_column("service", width=9, key="service")
        table.add_column("project", width=24, key="project")
        table.add_column("what", width=34, key="what")
        table.add_column("error", width=64, key="error")
        self.paint_bar()
        self.reload()
        self.set_interval(POLL_SECONDS, self.poll)
        self.set_interval(RELOAD_SECONDS, self.reload)
        self.set_interval(1.0, self.paint_bar)

    # ── drawing ──

    def paint_bar(self) -> None:
        line = Text()
        line.append(" ◉ SONAR ", style=f"bold reverse {BRAND}")
        line.append(f"  {self.backend.url}", style="bold")
        line.append(
            "   ● live" if self.live else "   ❚❚ paused",
            style="bold green" if self.live else "bold yellow",
        )
        line.append(f"   last {window_label(self.minutes)}", style="bold")
        if self.project:
            line.append(f"   project {self.project}", style=f"bold {BRAND}")
        if self.query_text:
            line.append(f"   search “{self.query_text}”", style="bold #5fd7ff")
        if self.shown != set(SERVICES):
            line.append(f"   only {', '.join(sorted(self.shown))}", style="bold #d787ff")
        if self.last_error:
            line.append(f"   ⚠ {self.last_error}", style="bold red")
        elif self.loaded_at:
            line.append(f"   updated {ago(self.loaded_at.isoformat())}", style="grey50")
        line.append(f"   {datetime.now().strftime('%H:%M:%S')}", style="grey62")
        self.query_one("#bar", Static).update(line)

    def paint_feed(self, keep_cursor: bool = True) -> None:
        table = self.query_one("#feed", DataTable)
        selected = None
        if keep_cursor and table.row_count:
            try:
                selected = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
            except Exception:  # an empty or just-cleared table has no cursor row
                selected = None
        table.clear()
        for item in self.items:
            table.add_row(
                Text(clock(item.get("at")), style="grey70"),
                service_text(item.get("service")),
                Text(shorten(item.get("project") or item.get("env") or "—", 23), style="bold"),
                Text(shorten(item.get("title"), 33)),
                error_line(item, 64),
                key=item["id"],
            )
        if selected is not None:
            for index, item in enumerate(self.items):
                if item["id"] == selected:
                    table.move_cursor(row=index, animate=False)
                    break
        self.query_one("#tiles", Tiles).show(self.counts, self.shown)
        self.show_detail()

    def current(self) -> dict[str, Any] | None:
        table = self.query_one("#feed", DataTable)
        if not table.row_count:
            return None
        try:
            key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        except Exception:  # no row under the cursor
            return None
        return next((i for i in self.items if i["id"] == key), None)

    def show_detail(self) -> None:
        self.query_one("#detail", Detail).show(self.current())

    @on(DataTable.RowHighlighted, "#feed")
    def highlighted(self) -> None:
        self.show_detail()

    @on(DataTable.RowSelected, "#feed")
    def selected(self) -> None:
        self.action_open_trace()

    # ── loading ──

    def filters(self) -> dict[str, Any]:
        services = sorted(self.shown) if self.shown != set(SERVICES) else None
        return {
            "minutes": self.minutes,
            "project": self.project,
            "services": services,
            "query": self.query_text,
        }

    @work(exclusive=True, group="reload")
    async def reload(self) -> None:
        try:
            answer = await self.backend.failures(**self.filters(), limit=KEEP)
            groups = await self.backend.top(minutes=self.minutes, project=self.project)
        except SonarError as error:
            self.last_error = str(error)
            self.paint_bar()
            return
        self.last_error = None
        self.loaded_at = datetime.now(UTC)
        self.items = answer["data"]
        self.counts = answer.get("counts") or {}
        self.query_one("#repeating", Repeating).show(groups)
        self.paint_feed()
        self.paint_bar()

    @work(exclusive=True, group="poll")
    async def poll(self) -> None:
        if not self.live:
            return
        newest = self.items[0]["at"] if self.items else None
        try:
            answer = await self.backend.failures(**self.filters(), after=newest, limit=100)
        except SonarError as error:
            self.last_error = str(error)
            return
        self.last_error = None
        self.loaded_at = datetime.now(UTC)
        known = {i["id"] for i in self.items}
        fresh = [i for i in answer["data"] if i["id"] not in known]
        if fresh:
            self.items = (fresh + self.items)[:KEEP]
            self.counts = {
                **self.counts,
                **{
                    s: self.counts.get(s, 0) + sum(1 for i in fresh if i["service"] == s)
                    for s in SERVICES
                },
            }
            self.paint_feed()
            if len(fresh) == 1:
                self.app.notify(
                    f"{fresh[0]['service']}: {shorten(fresh[0].get('title'), 40)}",
                    title="New failure",
                    severity="error",
                    timeout=4,
                )
            else:
                self.app.notify(
                    f"{len(fresh)} new failures", title="New failures", severity="error", timeout=4
                )

    # ── actions ──

    def action_open_trace(self) -> None:
        if self.asking:
            return
        item = self.current()
        if item is not None:
            self.app.push_screen(TraceScreen(self.backend, item["trace"]))

    def action_window(self) -> None:
        self.minutes = next_window(self.minutes)
        self.reload()
        self.paint_bar()

    def action_pause(self) -> None:
        self.live = not self.live
        self.paint_bar()

    def action_reload(self) -> None:
        self.reload()

    def action_clear(self) -> None:
        self.project, self.query_text, self.shown = None, None, set(SERVICES)
        self.reload()
        self.paint_bar()

    def action_only(self, service: str) -> None:
        if not service or self.shown == {service}:
            self.shown = set(SERVICES)
        else:
            self.shown = {service}
        self.reload()
        self.paint_bar()

    def action_ask(self, what: str) -> None:
        prompt = self.query_one("#prompt", Prompt)
        self.asking = what
        prompt.placeholder = {
            "search": "search the error messages, then enter (empty clears)",
            "project": "a project's slug, then enter (empty: every project)",
            "trace": "a request id, or job:… flow:… event:… webhook:… mail:…, then enter",
        }[what]
        prompt.value = {
            "search": self.query_text or "",
            "project": self.project or "",
            "trace": "",
        }[what]
        prompt.remove_class("hidden")
        prompt.focus()

    def action_cancel(self) -> None:
        if self.asking:
            self.close_prompt()

    def close_prompt(self) -> None:
        prompt = self.query_one("#prompt", Prompt)
        prompt.add_class("hidden")
        self.asking = None
        self.query_one("#feed", DataTable).focus()

    @on(Input.Submitted, "#prompt")
    def submitted(self, event: Input.Submitted) -> None:
        value = event.value.strip()
        what = self.asking
        self.close_prompt()
        if what == "search":
            self.query_text = value or None
            self.reload()
        elif what == "project":
            self.project = value or None
            self.reload()
        elif what == "trace" and value:
            self.app.push_screen(TraceScreen(self.backend, value))
        self.paint_bar()


class TraceScreen(Screen):
    """One trace: every part as a waterfall on the left, the chosen part's error and detail on the right."""

    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("backspace", "app.pop_screen", "Back", show=False),
        Binding("y", "copy", "Copy id"),
        Binding("e", "next_error", "Next error"),
        Binding("r", "reload", "Reload"),
        Binding("q", "app.quit", "Quit"),
    ]

    def __init__(self, backend: Backend, ref: str) -> None:
        super().__init__()
        self.backend = backend
        self.ref = ref
        self.data: dict[str, Any] | None = None
        self.by_id: dict[str, dict[str, Any]] = {}

    def compose(self) -> ComposeResult:
        yield Static(id="trace-bar")
        with Horizontal(id="trace-body"):
            yield Tree("trace", id="steps")
            with VerticalScroll(id="part-box"):
                yield Static(id="part")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#trace-bar", Static).update(
            Text(f" Loading the trace for {self.ref} …", style="bold")
        )
        self.load()

    @work(exclusive=True)
    async def load(self) -> None:
        try:
            self.data = await self.backend.trace(self.ref)
        except SonarError as error:
            self.query_one("#trace-bar", Static).update(Text(f" ⚠ {error}", style="bold red"))
            self.query_one("#part", Static).update(Text("Press escape to go back.", style="grey62"))
            return
        self.paint()

    def paint(self) -> None:
        data = self.data or {}
        failed = data.get("status") == "failed"
        line = Text()
        line.append(" TRACE ", style=f"bold reverse {BRAND}")
        line.append(f"  {data.get('request_id') or self.ref}", style="bold")
        line.append(
            "   ✗ failed" if failed else "   ✓ ok", style="bold red" if failed else "bold green"
        )
        line.append(f"   {duration(data.get('duration_ms'))}", style="bold")
        line.append(f"   {len(data.get('nodes') or [])} parts", style="grey70")
        if data.get("projects"):
            line.append(f"   project {', '.join(data['projects'])}", style=f"bold {BRAND}")
        if data.get("envs"):
            line.append(f"   env {', '.join(data['envs'])}", style="grey70")
        line.append(f"   started {clock(data.get('started_at'))}", style="grey62")
        self.query_one("#trace-bar", Static).update(line)

        tree = self.query_one("#steps", Tree)
        tree.clear()
        tree.root.set_label(Text("waterfall", style="bold"))
        tree.show_root = False
        total = data.get("duration_ms")
        self.by_id = {}
        # open on where it broke: the first failing step or span inside a part, else the first failing part
        failing_leaf: TreeNode | None = None
        failing_part: TreeNode | None = None
        for node in data.get("nodes") or []:
            branch = tree.root.add(
                self.label(node, total), data=node["id"], expand=bool(node.get("error"))
            )
            self.by_id[node["id"]] = node
            if node.get("error") and failing_part is None:
                failing_part = branch
            for child in node.get("children") or []:
                leaf = branch.add_leaf(self.label(child, total, depth=1), data=child["id"])
                self.by_id[child["id"]] = child
                if child.get("error") and failing_leaf is None:
                    failing_leaf = leaf
        first_error = failing_leaf or failing_part
        tree.root.expand()
        tree.focus()
        target = first_error or (tree.root.children[0] if tree.root.children else None)
        if target is not None:
            # the tree lays out its rows on the next refresh: move the cursor once they exist
            self.call_after_refresh(tree.move_cursor, target)
            self.show_part(target.data)

    def label(self, node: dict[str, Any], total: float | None, depth: int = 0) -> Text:
        failed = node.get("status") in ("failed", "error") or bool(node.get("error"))
        text = Text()
        text.append_text(status_text("failed" if failed else node.get("status")))
        text.append(" ")
        if depth == 0:
            text.append(
                f"{node.get('service', ''):<9}",
                style=SERVICE_STYLE.get(node.get("service") or "", "bold"),
            )
        # a child sits 2 cells further right than its parent (the guide is 4 cells, the parent's arrow 2) and has no service column: pad its name so every bar lines up
        name_width = 34 if depth == 0 else 34 + 9 - 2
        text.append(
            f"{shorten(node.get('name'), name_width):<{name_width}} ",
            style="bold" if depth == 0 else "",
        )
        text.append_text(bar(node.get("offset_ms"), node.get("duration_ms"), total, failed=failed))
        text.append(f" {duration(node.get('duration_ms')):>8}", style="grey70")
        return text

    @on(Tree.NodeHighlighted, "#steps")
    def highlighted(self, event: Tree.NodeHighlighted) -> None:
        self.show_part(event.node.data)

    def show_part(self, node_id: Any) -> None:
        node = self.by_id.get(node_id) if node_id else None
        part = self.query_one("#part", Static)
        if node is None:
            part.update("")
            return
        parts: list[Any] = []
        head = Text()
        head.append_text(service_text(node.get("service")))
        head.append(f"  {node.get('name')}\n", style="bold")
        head.append(
            f"{node.get('status')}", style="bold red" if node.get("error") else "bold green"
        )
        head.append(
            f"   {duration(node.get('duration_ms'))}   at +{duration(node.get('offset_ms'))}   {clock(node.get('start'))}",
            style="grey70",
        )
        if node.get("env"):
            head.append(f"\nenvironment {node['env']}", style="grey62")
        parts.append(head)
        error = node.get("error")
        if error:
            box = Text("\n\n")
            box.append(" ERROR ", style="bold reverse red")
            box.append(f"  {error.get('kind') or ''}\n", style="bold red")
            box.append(f"{error.get('message') or ''}\n", style="white")
            if error.get("step"):
                box.append("\nbroke at  ", style="grey62")
                box.append(f"{error['step']}\n", style="bold")
            if error.get("traceback"):
                box.append("\nwhere in your code\n", style="grey62")
                box.append(f"{error['traceback']}\n", style="#ffaf87")
            parts.append(box)
        detail = {
            k: v for k, v in (node.get("detail") or {}).items() if v not in (None, "", [], {})
        }
        logs = detail.pop("logs", None)
        if detail:
            facts = Text("\n\ndetail\n", style=f"bold {BRAND}")
            for key, value in detail.items():
                facts.append(f"{key:<16}", style="grey62")
                shown = (
                    value
                    if isinstance(value, str)
                    else json.dumps(value, default=str, ensure_ascii=False)
                )
                facts.append(f"{shorten(shown, 400)}\n")
            parts.append(facts)
        if logs:
            lines = Text("\nlogs\n", style=f"bold {BRAND}")
            for entry in logs[-20:]:
                level = str(entry.get("level", "")).upper()
                lines.append(
                    f"{level:<8}", style="bold red" if level in ("ERROR", "CRITICAL") else "grey62"
                )
                lines.append(f"{shorten(entry.get('message'), 200)}\n")
            parts.append(lines)
        part.update(Group(*parts))

    def action_copy(self) -> None:
        ref = (self.data or {}).get("request_id") or self.ref
        self.app.copy_to_clipboard(ref)
        self.app.notify(f"Copied {ref}", timeout=2)

    def action_next_error(self) -> None:
        tree = self.query_one("#steps", Tree)
        nodes: list[TreeNode] = []

        def walk(node: TreeNode) -> None:
            for child in node.children:
                nodes.append(child)
                walk(child)

        walk(tree.root)
        failing = [n for n in nodes if (self.by_id.get(n.data) or {}).get("error")]
        if not failing:
            self.app.notify("Nothing failed in this trace.", timeout=2)
            return
        current = tree.cursor_node
        later = (
            [n for n in failing if current is None or nodes.index(n) > nodes.index(current)]
            if current in nodes
            else failing
        )
        target = (later or failing)[0]
        if target.parent is not None:
            target.parent.expand()
        tree.move_cursor(target)

    def action_reload(self) -> None:
        self.load()


class Sonar(App):
    """``python -m pawabase_sonar``: see :mod:`pawabase_sonar`."""

    TITLE = "Sonar"
    CSS_PATH = "sonar.tcss"
    ENABLE_COMMAND_PALETTE = False

    def __init__(
        self,
        backend: Backend,
        *,
        minutes: int = 60,
        project: str | None = None,
        trace: str | None = None,
    ) -> None:
        super().__init__()
        self.backend = backend
        self.minutes = minutes
        self.project = project
        self.first_trace = trace

    def on_mount(self) -> None:
        self.push_screen(FeedScreen(self.backend, minutes=self.minutes, project=self.project))
        if self.first_trace:
            self.push_screen(TraceScreen(self.backend, self.first_trace))

    async def on_unmount(self) -> None:
        await self.backend.close()


__all__ = ["FeedScreen", "Sonar", "TraceScreen"]
