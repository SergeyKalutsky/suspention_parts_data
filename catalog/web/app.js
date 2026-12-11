const categories = document.querySelector("#categories");
const search = document.querySelector("#query");
const gap = document.querySelector("#gap");
const count = document.querySelector("#result-count");
const results = document.querySelector("#results");
const initial = new URLSearchParams(location.search);
let category = initial.get("category") || "";
let listRequest;
let searchTimer;

search.value = initial.get("q") || "";
gap.value = initial.get("gap") || "";

function node(tag, value = "", className = "") {
    const element = document.createElement(tag);
    element.textContent = value;
    if (className) element.className = className;
    return element;
}

function renderCategories(data) {
    const choices = [{id: "", label: "All parts", count: data.total}, ...data.categories];
    categories.replaceChildren(...choices.map((choice) => {
        const button = node("button", choice.label + " · " + choice.count);
        button.type = "button";
        button.dataset.category = choice.id;
        button.setAttribute("aria-pressed", String(choice.id === category));
        return button;
    }));
}

function renderList(data, query) {
    if (!categories.children.length) renderCategories(data);
    count.textContent = data.articles.length + " of " + data.total + " articles";
    results.replaceChildren(...data.articles.map((article) => {
        const tr = node("tr");
        const code = node("td");
        const link = node("a", article.code, "code");
        link.href = "/articles/" + article.code + query;
        code.append(link);
        const application = node("td", article.application || "—");
        if (article.position) application.append(node("span", article.position, "row-note muted"));
        if (article.matches.length) {
            application.append(node("span", "Matched " + article.matches.join(" · "), "row-note muted"));
        }
        const oe = node("td", article.oe_count + " listed");
        oe.append(node("span", article.confirmed_oe + " confirmed", "row-note muted"));
        tr.append(code, node("td", article.category), application, oe);
        return tr;
    }));
    if (!data.articles.length) {
        const empty = node("td", "No articles match these filters.");
        empty.colSpan = 4;
        results.append(node("tr"));
        results.lastChild.append(empty);
    }
}

async function loadList() {
    listRequest?.abort();
    listRequest = new AbortController();
    const query = new URLSearchParams();
    if (search.value) query.set("q", search.value);
    if (category) query.set("category", category);
    if (gap.value) query.set("gap", gap.value);
    const suffix = query.size ? "?" + query : "";
    history.replaceState(null, "", "/" + suffix);
    try {
        const response = await fetch("/api/articles" + suffix, { signal: listRequest.signal });
        if (!response.ok) throw new Error("Could not load catalog data.");
        renderList(await response.json(), suffix);
    } catch (error) {
        if (error.name !== "AbortError") count.textContent = error.message;
    }
}

categories.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    category = button.dataset.category;
    for (const choice of categories.children) choice.setAttribute("aria-pressed", String(choice === button));
    loadList();
});
search.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadList, 160);
});
gap.addEventListener("change", loadList);
loadList();
