// VS Code's find box for CodeMirror: how many were found, its three switches, and replace behind an arrow.
import { closeSearchPanel, findNext, findPrevious, getSearchQuery, replaceAll, replaceNext, search, SearchQuery, setSearchQuery } from "@codemirror/search";
import { runScopeHandlers } from "@codemirror/view";

const MOST = 999;
const DRAWN = {
  open: "M6 4l4 4-4 4", up: "M8 13V3M4 7l4-4 4 4", down: "M8 3v10M4 9l4 4 4-4", close: "M4 4l8 8M12 4l-8 8",
  one: "M3 4h6M3 8h4M9 11l2 2 3-4", all: "M3 4h10M3 8h4M7 12l2 2 5-6",
};

function made(tag, properties, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children);
  return node;
}

function drawn(path) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  for (const [name, value] of Object.entries({ viewBox: "0 0 16 16", width: 16, height: 16, fill: "none", stroke: "currentColor", "stroke-width": 1.2, "aria-hidden": "true" })) svg.setAttribute(name, value);
  svg.appendChild(document.createElementNS("http://www.w3.org/2000/svg", "path")).setAttribute("d", path);
  return svg;
}

function button(label, face, onclick) {
  const node = made("button", { type: "button", title: label, onclick }, face);
  node.setAttribute("aria-label", label);
  return node;
}

function field(label, name) {
  const node = made("input", { type: "text", name, placeholder: label, spellcheck: false, autocomplete: "off" });
  node.setAttribute("aria-label", label);
  return node;
}

/** "2 of 7", or how many when none of them is picked. */
function counted(state, query) {
  if (!query.search) return "";
  if (!query.valid) return "Not a pattern";
  const { from, to } = state.selection.main;
  const found = query.getCursor(state);
  let total = 0, now = 0;
  for (let next = found.next(); !next.done; next = found.next()) {
    if (total === MOST) return `${now || "?"} of ${MOST}+`;
    total += 1;
    if (next.value.from === from && next.value.to === to) now = total;
  }
  return total ? `${now || "?"} of ${total}` : "No results";
}

function panel(view) {
  let query = getSearchQuery(view.state);
  const what = field("Find", "search");
  const by = field("Replace", "replace");
  const count = made("span", { className: "cm-find-count" });
  count.setAttribute("aria-live", "polite");
  what.setAttribute("main-field", "true"); // where CodeMirror puts the cursor when the box is opened again

  const commit = () => {
    const next = new SearchQuery({ search: what.value, replace: by.value, literal: !query.regexp, caseSensitive: query.caseSensitive, wholeWord: query.wholeWord, regexp: query.regexp });
    if (!next.eq(query)) view.dispatch({ effects: setSearchQuery.of(next) });
  };
  const choice = (label, face, key) => {
    const node = button(label, face, () => {
      const { search: text, replace, caseSensitive, wholeWord, regexp } = query;
      const asked = { search: text, replace, caseSensitive, wholeWord, regexp, [key]: !query[key] };
      view.dispatch({ effects: setSearchQuery.of(new SearchQuery({ ...asked, literal: !asked.regexp })) });
    });
    return { node, show: () => node.setAttribute("aria-pressed", String(query[key])) };
  };
  const choices = [choice("Match case", "Aa", "caseSensitive"), choice("Match whole word", "ab", "wholeWord"), choice("Use a regular expression", ".*", "regexp")];
  choices[1].node.style.textDecoration = "underline";

  const second = made("div", { className: "cm-find-row", hidden: true }, made("div", { className: "cm-find-field" }, by),
    button("Replace", drawn(DRAWN.one), () => replaceNext(view)), button("Replace all", drawn(DRAWN.all), () => replaceAll(view)));
  const arrow = button("Show replace", drawn(DRAWN.open), () => {
    second.hidden = !second.hidden;
    arrow.setAttribute("aria-expanded", String(!second.hidden));
    (second.hidden ? what : by).focus();
  });
  arrow.className = "cm-find-arrow";
  arrow.setAttribute("aria-expanded", "false");

  const dom = made("div", { className: "cm-find" }, arrow, made("div", {},
    made("div", { className: "cm-find-row" }, made("div", { className: "cm-find-field" }, what, ...choices.map((one) => one.node)), count,
      button("Previous match", drawn(DRAWN.up), () => findPrevious(view)), button("Next match", drawn(DRAWN.down), () => findNext(view)),
      button("Close", drawn(DRAWN.close), () => closeSearchPanel(view))),
    second));
  dom.addEventListener("input", commit);
  dom.addEventListener("keydown", (event) => {
    if (runScopeHandlers(view, event, "search-panel")) event.preventDefault();
    else if (event.key === "Enter" && event.target === what) { event.preventDefault(); (event.shiftKey ? findPrevious : findNext)(view); }
    else if (event.key === "Enter" && event.target === by) { event.preventDefault(); replaceNext(view); }
  });

  const show = (state) => {
    if (what.value !== query.search) what.value = query.search;
    if (by.value !== query.replace) by.value = query.replace;
    choices.forEach((one) => one.show());
    count.textContent = counted(state, query);
  };
  show(view.state);
  return {
    dom, top: true,
    mount: () => what.select(),
    update(update) {
      const next = getSearchQuery(update.state);
      const changed = !next.eq(query);
      query = next;
      if (changed || update.docChanged || update.selectionSet) show(update.state);
    },
  };
}

export const find = search({ top: true, createPanel: panel });
