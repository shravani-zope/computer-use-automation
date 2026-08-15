"""Web surface: Playwright + accessibility catalog, not CSS selectors.

The catalog is what the model sees. Durable locators (role + name + frame)
are what the artifact stores. That seam is how a desktop adapter would plug
in later: same CatalogEntry / Target, different OS a11y backend.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

from cua.schema.runtime import ActResult, AgentDecision, CatalogEntry, Observation
from cua.surface.locators import LocatorError, iter_frames

INTERACTIVE_ROLES = {
    "button",
    "link",
    "textbox",
    "searchbox",
    "combobox",
    "checkbox",
    "radio",
    "menuitem",
    "tab",
    "option",
    "spinbutton",
}
READABLE_ROLES = INTERACTIVE_ROLES | {"heading", "alert", "dialog", "table", "caption", "status"}


class WebSurface:
    def __init__(
        self,
        page: Page,
        context: BrowserContext,
        playwright: Playwright | None = None,
        browser: Browser | None = None,
        own: bool = False,
    ) -> None:
        self.page = page
        self.context = context
        self._playwright = playwright
        self._browser = browser
        self._own = own

    @classmethod
    def launch(
        cls,
        *,
        headed: bool = False,
        cdp_port: int | None = None,
        user_data_dir: str | Path | None = None,
    ) -> WebSurface:
        pw = sync_playwright().start()
        args = []
        if cdp_port:
            args.append(f"--remote-debugging-port={cdp_port}")
        launch_kwargs = {"headless": not headed, "args": args}
        if user_data_dir:
            context = pw.chromium.launch_persistent_context(str(user_data_dir), **launch_kwargs)
            page = context.pages[0] if context.pages else context.new_page()
            return cls(page=page, context=context, playwright=pw, own=True)
        browser = pw.chromium.launch(**launch_kwargs)
        context = browser.new_context(viewport={"width": 1100, "height": 800})
        context.set_default_timeout(5000)
        page = context.new_page()
        return cls(page=page, context=context, playwright=pw, browser=browser, own=True)

    def goto(self, url: str) -> None:
        self.page.goto(url, wait_until="domcontentloaded")
        try:
            self.page.wait_for_selector("frameset, frame, iframe", timeout=3000)
        except Exception:
            pass
        # Frameset children load after the parent document.
        try:
            self.page.wait_for_function("() => window.frames && window.frames.length > 0", timeout=3000)
        except Exception:
            pass
        self.page.wait_for_timeout(200)

    def close(self) -> None:
        if not self._own:
            return
        try:
            self.context.close()
        except Exception:
            pass
        try:
            if self._browser:
                self._browser.close()
        except Exception:
            pass
        try:
            if self._playwright:
                self._playwright.stop()
        except Exception:
            pass

    def screenshot(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=True)
        return path

    def work_text(self) -> tuple[str, str]:
        """Cheap peek for replay: (url, visible text of the work surface)."""
        url = self.page.url
        try:
            work = next((f for f in self.page.frames if f.name == "work"), None)
            frame = work or self.page.main_frame
            text = frame.locator("body").inner_text(timeout=800)
        except Exception:
            text = ""
        return url, text or ""

    def observe(self) -> Observation:
        self.page.wait_for_timeout(50)
        catalog: list[CatalogEntry] = []
        alerts: list[str] = []
        n = 0
        snap = ""
        for frame in iter_frames(self.page):
            try:
                snap = frame.locator("body").inner_text(timeout=800)
            except Exception:
                snap = ""
            try:
                entries, frame_alerts = _catalog_frame(frame, n)
            except Exception:
                entries, frame_alerts = [], []
            catalog.extend(entries)
            alerts.extend(frame_alerts)
            n += len(entries)
        excerpt = ""
        try:
            work = next((f for f in self.page.frames if f.name == "work"), None)
            if work:
                excerpt = work.locator("body").inner_text(timeout=800)[:1500]
            else:
                excerpt = self.page.locator("body").inner_text(timeout=800)[:1500]
        except Exception:
            excerpt = snap[:1500] if snap else ""
        return Observation(
            url=self.page.url,
            title=self.page.title(),
            frame_names=[f.name or f.url for f in self.page.frames],
            catalog=catalog,
            alerts=alerts,
            text_excerpt=excerpt,
        )

    def act(self, decision: AgentDecision, observation: Observation) -> ActResult:
        if decision.action == "wait":
            self.page.wait_for_timeout(int(decision.value or 800))
            return ActResult(ok=True)
        if decision.action in {"done", "escalate"}:
            return ActResult(ok=True)

        entry = observation.by_ref(decision.ref) if decision.ref else None
        if decision.action == "extract":
            extracted: dict[str, str] = {}
            for item in decision.extracts:
                ref = item.get("ref")
                out = item.get("output")
                if not ref or not out:
                    continue
                node = observation.by_ref(ref)
                if node is None:
                    return ActResult(ok=False, error=f"extract ref {ref} missing from catalog")
                extracted[out] = _read_entry(self.page, node)
            return ActResult(ok=True, extracted=extracted)

        if entry is None:
            return ActResult(ok=False, error="missing element ref")

        loc = _playwright_locator(self.page, entry)
        try:
            if decision.action in {"click", "dismiss"}:
                loc.click(timeout=4000)
            elif decision.action == "fill":
                value = decision.value or ""
                loc.click(timeout=4000)
                loc.fill(value, timeout=4000)
            elif decision.action == "press":
                loc.press(decision.key or "Enter")
            else:
                return ActResult(ok=False, error=f"unsupported action {decision.action}")
        except Exception as exc:  # noqa: BLE001
            return ActResult(ok=False, error=str(exc))
        self.page.wait_for_timeout(250)
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=4000)
        except Exception:
            pass
        return ActResult(ok=True)

    def inject_operator_banner(self, session_id: str) -> None:
        script = f"""
        (() => {{
          if (document.getElementById('cua-operator-banner')) return;
          const b = document.createElement('div');
          b.id = 'cua-operator-banner';
          b.setAttribute('role', 'status');
          b.textContent = 'OPERATOR CONTROL — live session {session_id}. Finish the step, then: cua operator resume --session {session_id}';
          b.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:99999;background:#7a1f1f;color:#fff;font:12px Tahoma;padding:6px 10px;';
          (document.body || document.documentElement).appendChild(b);
        }})();
        """
        for frame in self.page.frames:
            try:
                frame.evaluate(script)
            except Exception:
                continue

    def remove_operator_banner(self) -> None:
        script = """
        (() => { const b = document.getElementById('cua-operator-banner'); if (b) b.remove(); })();
        """
        for frame in self.page.frames:
            try:
                frame.evaluate(script)
            except Exception:
                continue


def _playwright_locator(page: Page, entry: CatalogEntry):
    frame = next((f for f in page.frames if f.name == entry.frame), None)
    if frame is None and entry.frame:
        # url fragment fallback
        frame = next((f for f in page.frames if entry.frame in (f.url or "")), None)
    frame = frame or page.main_frame
    kwargs = {}
    if entry.name:
        kwargs["name"] = re.compile(rf"^{re.escape(entry.name)}$") if entry.name else None
        # Prefer exact accessible name; fall back to substring if needed.
        try:
            loc = frame.get_by_role(entry.role, name=entry.name, exact=True)
            if loc.count() > 0:
                return loc.nth(entry.nth)
        except Exception:
            pass
    loc = frame.get_by_role(entry.role, name=entry.name or None)
    return loc.nth(entry.nth)


def _read_entry(page: Page, entry: CatalogEntry) -> str:
    if entry.value:
        return entry.value
    try:
        loc = _playwright_locator(page, entry)
        return (loc.inner_text(timeout=1500) or "").strip()
    except Exception:
        return entry.name or ""


def _catalog_frame(frame, start: int) -> tuple[list[CatalogEntry], list[str]]:
    entries: list[CatalogEntry] = []
    alerts: list[str] = []
    frame_name = frame.name or None
    n = start

    def add(role: str, name: str, *, clickable: bool = False, editable: bool = False, value: str | None = None, nth: int = 0) -> None:
        nonlocal n
        n += 1
        entries.append(
            CatalogEntry(
                ref=f"e{n}",
                role=role,
                name=(name or "").strip()[:120],
                frame=frame_name,
                nth=nth,
                value=value,
                clickable=clickable,
                editable=editable,
            )
        )

    # Alerts first — these drive business outcomes.
    for i, node in enumerate(frame.get_by_role("alert").all()):
        try:
            if not node.is_visible(timeout=0):
                continue
            text = (node.inner_text(timeout=800) or "").strip()
        except Exception:
            continue
        if text:
            alerts.append(text)
            add("alert", text[:120], nth=i)

    for i, node in enumerate(frame.get_by_role("dialog").all()):
        try:
            if not node.is_visible(timeout=0):
                continue
            name = node.get_attribute("aria-label") or (node.inner_text() or "")[:80]
        except Exception:
            continue
        add("dialog", name, clickable=False, nth=i)

    for role, clickable, editable in (
        ("textbox", False, True),
        ("searchbox", False, True),
        ("button", True, False),
        ("link", True, False),
        ("combobox", True, True),
        ("checkbox", True, False),
    ):
        seen: dict[str, int] = {}
        for node in frame.get_by_role(role).all():
            try:
                if not node.is_visible(timeout=0):
                    continue
                name = (node.get_attribute("aria-label") or "").strip()
                if not name and role in {"textbox", "searchbox", "combobox"}:
                    name = (
                        node.evaluate(
                            """el => {
                              const id = el.id;
                              if (id) {
                                const lab = document.querySelector('label[for="' + id + '"]');
                                if (lab) return (lab.innerText || '').trim();
                              }
                              const wrap = el.closest('label');
                              if (wrap) return (wrap.innerText || '').trim();
                              return el.placeholder || '';
                            }"""
                        )
                        or ""
                    )
                if not name:
                    name = (node.inner_text() or node.get_attribute("placeholder") or node.get_attribute("name") or "")[:80]
                value = None
                if editable:
                    try:
                        value = node.input_value()
                    except Exception:
                        value = None
            except Exception:
                continue
            name = (name or role).strip()
            nth = seen.get(name, 0)
            seen[name] = nth + 1
            add(role, name, clickable=clickable, editable=editable, value=value, nth=nth)

    for i, node in enumerate(frame.get_by_role("heading").all()):
        try:
            if not node.is_visible(timeout=0):
                continue
            add("heading", (node.inner_text() or "")[:80], nth=i)
        except Exception:
            continue

    for i, table in enumerate(frame.get_by_role("table").all()):
        if (frame.name or "") == "chrome":
            break
        try:
            if not table.is_visible(timeout=0):
                continue
            caption = ""
            try:
                caption = table.locator("caption").inner_text(timeout=300)
            except Exception:
                caption = table.get_attribute("aria-label") or f"table-{i}"
            add("table", caption, nth=i)
            rows = table.locator("tr").all()
            for r in rows[:12]:
                cells = r.locator("td,th").all()
                texts = []
                for c in cells:
                    try:
                        texts.append((c.inner_text() or "").strip())
                    except Exception:
                        texts.append("")
                line = " | ".join(t for t in texts if t)
                if line:
                    add("row", line[:160], clickable=True)
        except Exception:
            continue

    return entries, alerts


AuthHook = Callable[[WebSurface], None]
