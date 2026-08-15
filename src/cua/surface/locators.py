"""Resolve artifact locators against a live Playwright page (all frames)."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import Frame, Locator as PwLocator, Page, TimeoutError as PwTimeout

from cua.schema.artifact import Locator, Target


class LocatorError(LookupError):
    pass


def iter_frames(page: Page) -> list[Frame]:
    frames = list(page.frames)
    # Prefer named work frames first — that's where the app actually lives.
    frames.sort(key=lambda f: (0 if (f.name or "") in {"work", "main", "app"} else 1, f.name or ""))
    return frames


def frames_for(page: Page, locator: Locator) -> list[Frame]:
    if locator.frame:
        named = [f for f in page.frames if f.name == locator.frame]
        if named:
            return named
    return iter_frames(page)


def _apply_nth(loc: PwLocator, nth: int | None) -> PwLocator:
    if nth is None:
        return loc.first
    return loc.nth(nth)


def _resolve_in_frame(frame: Frame, loc: Locator, inputs: dict[str, str]) -> PwLocator:
    name = loc.name
    if loc.name_from_input:
        name = inputs.get(loc.name_from_input, name)

    if loc.by == "role":
        kwargs: dict[str, Any] = {}
        if name:
            kwargs["name"] = name
            kwargs["exact"] = loc.exact
        pw = frame.get_by_role(loc.role or "generic", **kwargs)
        return _apply_nth(pw, loc.nth)

    if loc.by == "label":
        return _apply_nth(frame.get_by_label(loc.text or name or "", exact=loc.exact), loc.nth)

    if loc.by == "placeholder":
        return _apply_nth(frame.get_by_placeholder(loc.text or name or "", exact=loc.exact), loc.nth)

    if loc.by == "text":
        return _apply_nth(frame.get_by_text(loc.text or name or "", exact=loc.exact), loc.nth)

    if loc.by == "captioned_table":
        caption = loc.caption or name or ""
        return _apply_nth(frame.get_by_role("table", name=caption), loc.nth)

    if loc.by == "row_link":
        cell = inputs.get(loc.cell_equals_input or "", loc.text or "")
        row = frame.locator("tr", has_text=cell)
        link_name = loc.link_name
        if link_name:
            return row.get_by_role("link", name=link_name).first
        return row.get_by_role("link").first

    if loc.by == "labeled_value":
        label = loc.text or loc.name or ""
        # "Name: A. Rivera" — the containing block, not the label element alone.
        return frame.get_by_text(label).first.locator("xpath=ancestor-or-self::*[self::p or self::td or self::div][1]")

    if loc.by == "cell_pair":
        table = frame.get_by_role("table", name=loc.caption) if loc.caption else frame.get_by_role("table")
        table = table.first
        col_idx = -1
        if loc.column:
            header = table.locator("tr").first
            try:
                cells = header.locator("th,td").all()
            except Exception:
                cells = []
            for i, cell in enumerate(cells):
                try:
                    header_text = cell.inner_text(timeout=500)
                except Exception:
                    continue
                if loc.column.lower() in (header_text or "").lower():
                    col_idx = i
                    break
        row = table.locator("tr", has_text=loc.row_header or "")
        if col_idx >= 0:
            return row.locator("td,th").nth(col_idx)
        return row.locator("td").last

    raise LocatorError(f"unknown locator strategy {loc.by}")


def resolve_locator(page: Page, loc: Locator, inputs: dict[str, str] | None = None) -> tuple[Frame, PwLocator]:
    inputs = inputs or {}
    last_err: Exception | None = None
    for frame in frames_for(page, loc):
        try:
            pw = _resolve_in_frame(frame, loc, inputs)
            if pw.count() > 0 and pw.first.is_visible(timeout=0):
                return frame, pw
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            continue
    raise LocatorError(f"could not resolve {loc.model_dump()} ({last_err})")


def resolve_target(page: Page, target: Target, inputs: dict[str, str] | None = None) -> tuple[Frame, PwLocator, Locator]:
    chain = [target.primary, *target.fallbacks]
    errors: list[str] = []
    for loc in chain:
        try:
            frame, pw = resolve_locator(page, loc, inputs)
            return frame, pw, loc
        except LocatorError as exc:
            errors.append(str(exc))
    raise LocatorError(f"target {target.control_id} missed all locators: {errors}")


def read_locator_text(page: Page, loc: Locator, inputs: dict[str, str] | None = None) -> str:
    _, pw = resolve_locator(page, loc, inputs)
    try:
        text = pw.inner_text(timeout=2000)
    except PwTimeout:
        text = pw.text_content() or ""
    return (text or "").strip()
