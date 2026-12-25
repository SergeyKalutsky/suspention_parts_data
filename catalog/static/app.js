customElements.define("assembly-picker", class extends HTMLElement {
    connectedCallback() {
        const select = this.querySelector("select");
        const input = this.querySelector("input");
        const list = this.querySelector("[role=listbox]");
        const empty = this.querySelector("[role=status]");
        const options = [...select.options].slice(1);
        select.hidden = true;
        select.required = false;
        input.hidden = input.disabled = false;
        let active;
        const highlight = row => {
            active?.setAttribute("aria-selected", "false");
            active = row;
            if (!row) return input.removeAttribute("aria-activedescendant");
            row.setAttribute("aria-selected", "true");
            input.setAttribute("aria-activedescendant", row.id);
            row.scrollIntoView({block: "nearest"});
        };
        const close = () => {
            highlight(null);
            list.hidden = empty.hidden = true;
            input.setAttribute("aria-expanded", "false");
        };
        const choose = row => {
            select.value = row.dataset.code;
            input.value = row.textContent;
            input.setCustomValidity("");
            close();
        };
        const show = () => {
            const terms = select.value ? [] : input.value.trim().toLowerCase().split(/\s+/);
            const matches = options.filter(o => terms.every(t => o.text.toLowerCase().includes(t)));
            list.replaceChildren(...matches.map(option => {
                const row = document.createElement("div");
                row.role = "option";
                row.id = "match-" + option.value;
                row.dataset.code = option.value;
                row.textContent = option.text;
                row.onmousedown = e => e.preventDefault();
                row.onclick = () => choose(row);
                return row;
            }));
            list.hidden = !matches.length;
            empty.hidden = !!matches.length;
            input.setAttribute("aria-expanded", String(!list.hidden));
            highlight(list.querySelector('[data-code="' + select.value + '"]') || list.firstElementChild);
        };
        input.oninput = () => {
            select.value = "";
            input.setCustomValidity("Choose an article from the results.");
            show();
        };
        input.onfocus = () => {
            if (select.value) input.select();
            show();
        };
        input.onclick = () => { if (list.hidden) show(); };
        input.onblur = close;
        input.onkeydown = event => {
            if (event.isComposing) return;
            if (event.key === "Enter") {
                event.preventDefault();
                if (active) choose(active);
            } else if (event.key === "Escape" && (!list.hidden || !empty.hidden)) {
                event.preventDefault();
                close();
            } else if (["ArrowDown", "ArrowUp"].includes(event.key)) {
                event.preventDefault();
                if (!active) show();
                else highlight((event.key === "ArrowDown" ? active.nextElementSibling : active.previousElementSibling) || active);
            }
        };
        close();
    }
});

customElements.define("utility-picker", class extends HTMLElement {
    connectedCallback() {
        const search = this.querySelector('input[type="search"]');
        const all = this.querySelector("[data-visible]");
        const clear = this.querySelector("[data-clear]");
        const boxes = [...this.querySelectorAll('input[name="utility"]')];
        const list = this.querySelector(".utility-list");
        const refresh = () => {
            const visible = boxes.filter(box => !box.parentElement.hidden);
            const count = boxes.filter(box => box.checked).length;
            const shown = visible.filter(box => box.checked).length;
            all.checked = visible.length > 0 && shown === visible.length;
            all.indeterminate = shown > 0 && shown < visible.length;
            all.disabled = !visible.length;
            list.querySelector("small").hidden = visible.length > 0;
            this.querySelector("output").textContent = count + " selected" +
                (count > shown ? " (" + (count - shown) + " hidden)" : "");
            clear.disabled = this.querySelector('[type="submit"]').disabled = !count;
        };
        search.oninput = () => {
            const term = search.value.toLowerCase().replace(/[^a-z0-9]/g, "");
            for (const box of boxes) box.parentElement.hidden = !box.value.includes(term);
            list.scrollTop = 0;
            refresh();
        };
        this.onchange = event => {
            if (event.target === all) {
                for (const box of boxes) if (!box.parentElement.hidden) box.checked = all.checked;
            }
            refresh();
        };
        clear.onclick = () => {
            for (const box of boxes) box.checked = false;
            refresh();
        };
        search.onkeydown = event => { if (event.key === "Enter") event.preventDefault(); };
        search.oninput();
    }
});

customElements.define("brand-picker", class extends HTMLElement {
    constructor() {
        super();
        this.addEventListener("focusout", event => {
            if (!this.contains(event.relatedTarget)) this.querySelector(".brand-matches").hidden = true;
        });
    }

    connectedCallback() {
        const input = this.querySelector("input");
        const menu = this.querySelector(".brand-matches");
        const brands = JSON.parse(this.dataset.brands);
        const clean = text => text.trim().replace(/\s+/g, " ").toLowerCase();
        input.oninput = () => {
            menu.replaceChildren();
            menu.hidden = true;
            const term = clean(input.value);
            if (!term || input.readOnly) return;
            const matches = brands.filter(name => clean(name).includes(term))
                .sort((a, b) => clean(a).indexOf(term) - clean(b).indexOf(term));
            for (const name of matches.slice(0, 2)) {
                const button = document.createElement("button");
                button.type = "button";
                button.textContent = name;
                button.onmousedown = event => event.preventDefault();
                button.onclick = () => {
                    input.value = name;
                    menu.hidden = true;
                    input.focus();
                };
                menu.append(button);
            }
            menu.hidden = !matches.length;
        };
        this.onkeydown = event => {
            if (menu.hidden || event.isComposing) return;
            if (event.key === "Escape") {
                event.preventDefault();
                menu.hidden = true;
                input.focus();
            } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault();
                const items = [input, ...menu.children];
                const step = event.key === "ArrowDown" ? 1 : -1;
                items[(items.indexOf(event.target) + step + items.length) % items.length].focus();
            }
        };
    }
});

document.addEventListener("change", event => {
    if (event.target.id === "unchecked-only") {
        const status = document.querySelector('#filters select[name="checked"]');
        status.value = event.target.checked ? "0" : "";
        status.dispatchEvent(new Event("change", { bubbles: true }));
        return;
    }
    const form = event.target.closest(".match-form");
    if (!form) return;
    const all = form.querySelector(".select-all-oes input");
    if (!all) return;
    const options = form.querySelectorAll('input[name="oe"]');
    if (event.target === all) {
        for (const option of options) option.checked = all.checked;
    } else {
        const count = form.querySelectorAll('input[name="oe"]:checked').length;
        all.checked = count === options.length;
        all.indeterminate = count > 0 && !all.checked;
    }
});

document.addEventListener("click", event => {
    const close = event.target.closest("[data-close-editor]");
    if (close) return close.closest("dialog").close();
    const notesButton = event.target.closest("[data-open-notes]");
    if (notesButton) {
        const dialog = document.querySelector(".notes-dialog");
        const fields = dialog.querySelector("form").elements;
        const {claim, label, notes} = notesButton.dataset;
        fields.namedItem("action").value = claim ? "aftermarket_notes" : "notes";
        fields.namedItem("claim").value = claim || "";
        fields.namedItem("notes").value = claim ? notes : fields.namedItem("notes").defaultValue;
        dialog.querySelector("h2").textContent = claim ? "Notes · " + label : label;
        dialog.showModal();
        return;
    }
    const decision = event.target.closest("[data-review]");
    if (decision) {
        const dialog = document.querySelector(".review-dialog");
        const form = dialog.querySelector("form");
        form.reset();
        form.elements.namedItem("claim").value = decision.form.elements.namedItem("claim").value;
        form.elements.namedItem("status").value = decision.value;
        dialog.querySelector("h2").textContent = decision.title + " " + decision.dataset.review;
        dialog.querySelector(".primary").textContent = decision.title;
        dialog.dataset.status = decision.value;
        dialog.showModal();
        return;
    }
    const trigger = event.target.closest("[data-editor]");
    if (!trigger) return;
    const dialog = trigger.closest("main").querySelector("dialog.editor:not(.review-dialog,.notes-dialog,.bulk-dialog)");
    const form = dialog.querySelector("form");
    const fields = form.elements;
    const row = JSON.parse(trigger.dataset.editor);
    form.reset();
    dialog.querySelector("[data-mode]").textContent = row.id ? "Edit" : "Add";
    fields.namedItem("old").value = row.id ?? "";
    for (const key of ["label", "value"]) {
        const field = fields.namedItem(key);
        field.readOnly = Boolean(row.locked);
        if (row.id) field.value = row[key];
    }
    for (const key of ["oe_designation", "scope", "note"]) {
        if (row.annotation && fields.namedItem(key)) fields.namedItem(key).value = row.annotation[key] ?? "";
    }
    dialog.showModal();
    form.querySelector("input:not([type=hidden]):not([readonly])").focus();
});

document.addEventListener("click", event => {
    const arrow = event.target.closest(".photo-arrow");
    if (!arrow) return;
    const slides = [...arrow.parentElement.querySelectorAll(".slide")];
    const index = slides.findIndex(slide => !slide.hidden);
    slides[index].hidden = true;
    slides[(index + Number(arrow.dataset.step) + slides.length) % slides.length].hidden = false;
});

function updateSelection(root, selectAll) {
    const form = root.querySelector("#bulk");
    if (!form) return;
    const master = root.querySelector("[data-select-all]");
    const rows = [...root.querySelectorAll('input[form="bulk"]')];
    const visible = rows.filter(box => !box.closest("tr").hidden);
    for (const box of rows) {
        if (box.closest("tr").hidden) box.checked = false;
        else if (selectAll !== undefined) box.checked = selectAll;
    }
    const selected = visible.filter(box => box.checked);
    master.checked = selected.length > 0 && selected.length === visible.length;
    master.indeterminate = selected.length > 0 && !master.checked;
    const open = root.querySelector("[data-bulk-open]");
    open.hidden = !selected.length;
    open.querySelector("[data-count]").textContent = selected.length;
    form.querySelector(".selection").textContent = selected.length + " selected · " +
        selected.map(box => box.dataset.number).join(", ");
    const archived = selected.some(box => box.closest("tr").dataset.status === "archived");
    const approved = selected.every(box => box.closest("tr").dataset.status === "confirmed");
    for (const option of form.querySelectorAll(".choice input")) {
        option.checked = false;
        option.closest("label").hidden = (archived && option.value !== "brand") ||
            (option.value === "assign_oe" && !approved);
    }
    updateBulkAction(form);
}

function updateBulkAction(form) {
    const status = form.elements.namedItem("status").value;
    const picker = form.querySelector("brand-picker");
    picker.hidden = picker.querySelector("input").disabled = status !== "brand";
    const note = form.elements.namedItem("note");
    note.hidden = note.disabled = status !== "rejected";
    const parent = form.elements.namedItem("parent");
    if (parent) {
        parent.hidden = parent.disabled = status !== "assign_oe";
        if (parent.disabled) parent.value = "";
    }
    const apply = form.querySelector(".primary");
    apply.disabled = !status;
    apply.value = status === "brand" ? "brand" : "bulk_review";
}

document.addEventListener("click", event => {
    const open = event.target.closest("[data-bulk-open]");
    if (open) open.closest(".tools").querySelector(".bulk-dialog").showModal();
});

document.addEventListener("change", event => {
    const box = event.target;
    if (box.matches("#bulk [name=status]")) updateBulkAction(box.form);
    if (box.matches('[data-select-all],input[form="bulk"]')) {
        updateSelection(box.closest(".pane"), box.hasAttribute("data-select-all") ? box.checked : undefined);
    }
});

document.addEventListener("alpine:init", () => {
    Alpine.data("articlePanel", () => ({
        copyLabel: "Copy summary",
        visibleCount: "",
        photos: [],
        allPhotos: [],
        current: 0,
        caption: "",
        init() {
            this.allPhotos = JSON.parse(this.$root.querySelector("#photos-data").content.textContent);
            this.visibleCount = this.$root.querySelectorAll("tbody tr").length + " records";
        },
        filterRows(event) {
            const term = event.target.value.toLowerCase().trim();
            let count = 0;
            for (const tr of this.$root.querySelectorAll("tbody tr")) {
                tr.dataset.filterText ??= tr.innerText.toLowerCase();
                tr.hidden = !tr.dataset.filterText.includes(term);
                if (!tr.hidden) count++;
            }
            this.visibleCount = count + " records";
            updateSelection(this.$root);
            this.$root.querySelector("#none").hidden = count !== 0;
        },
        async copySummary() {
            const summary = this.$root.querySelector("#summary");
            try {
                await navigator.clipboard.writeText(summary.value);
                this.copyLabel = "Copied";
                setTimeout(() => { this.copyLabel = "Copy summary"; }, 1600);
            } catch {
                summary.hidden = false;
                summary.select();
            }
        },
        display(index) {
            this.current = (index + this.photos.length) % this.photos.length;
            const photo = this.photos[this.current];
            this.caption = (this.current + 1) + " / " + this.photos.length + " · " + photo.scope;
            this.$refs.image.src = "/photos/" + photo.photo_id;
        },
        openPhoto(event) {
            const button = event.currentTarget;
            // The header thumbnail belongs to the GS side of the comparison.
            const gallery = button.closest(".compare-photos") ||
                (button.matches(".thumb") && this.$root.querySelector(".compare-photos"));
            const indices = gallery
                ? Array.from(gallery.querySelectorAll(".slide"), slide => Number(slide.dataset.index))
                : this.allPhotos.map((_, index) => index);
            this.photos = indices.map(index => this.allPhotos[index]);
            this.display(indices.indexOf(Number(button.dataset.index)));
            for (const arrow of this.$refs.viewer.querySelectorAll(".bar button:not(:last-child)")) {
                arrow.hidden = this.photos.length < 2;
            }
            this.$refs.viewer.showModal();
        },
        previous() { this.display(this.current - 1); },
        next() { this.display(this.current + 1); },
        closePhoto() { this.$refs.viewer.close(); }
    }));
});

let listPosition = 0, horizontalPosition = 0;
const articlesToggle = document.querySelector("#toggle-articles");
const workspace = document.querySelector("#work");
const compactCompare = window.matchMedia("(max-width:900px)");
let articlesHidden = false;
try { articlesHidden = localStorage.getItem("articlesHidden") === "true"; } catch {}

function showArticles(show) {
    workspace.classList.toggle("articles-hidden", !show);
    articlesToggle.setAttribute("aria-expanded", String(show));
    articlesToggle.title = show ? "Hide articles" : "Show articles";
    articlesToggle.setAttribute("aria-label", articlesToggle.title);
    if (show) positionList();
}
function restoreArticles() {
    showArticles(!articlesHidden && !(compactCompare.matches && workspace.querySelector(".compare")));
}
articlesToggle.addEventListener("click", () => {
    articlesHidden = !workspace.classList.contains("articles-hidden");
    const list = document.querySelector("#list");
    if (articlesHidden) {
        listPosition = list.scrollTop;
        horizontalPosition = list.scrollLeft;
    }
    showArticles(!articlesHidden);
    try { localStorage.setItem("articlesHidden", String(articlesHidden)); } catch {}
});
compactCompare.addEventListener("change", restoreArticles);

function positionList() {
    const list = document.querySelector("#list");
    const current = list.querySelector("[aria-current]");
    list.scrollTop = listPosition;
    list.scrollLeft = horizontalPosition;
    if (current) {
        const area = list.getBoundingClientRect();
        const item = current.getBoundingClientRect();
        if (item.left < area.left || item.right > area.right) {
            list.scrollLeft += item.left - area.left - (area.width - item.width) / 2;
        }
        if (item.top < area.top || item.bottom > area.bottom) {
            list.scrollTop += item.top - area.top - (area.height - item.height) / 2;
        }
    }
}
document.addEventListener("DOMContentLoaded", restoreArticles);
document.addEventListener("htmx:beforeSwap", event => {
    horizontalPosition = document.querySelector("#list").scrollLeft;
    listPosition = event.detail.requestConfig.elt.id === "filters" ? 0 : document.querySelector("#list").scrollTop;
});
document.addEventListener("htmx:afterSwap", event => {
    document.querySelector("#error").hidden = true;
    document.querySelector("#tab").value = document.querySelector("#articles").dataset.tab;
    if (event.detail.requestConfig.elt.id === "filters") showArticles(true);
    else restoreArticles();
});
for (const name of ["htmx:responseError", "htmx:sendError"]) {
    document.addEventListener(name, () => { document.querySelector("#error").hidden = false; });
}
document.addEventListener("keydown", event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
        event.target.closest("input,textarea,select,dialog")) return;
    if (event.key === "/") {
        event.preventDefault();
        document.querySelector("#q").focus();
    }
    if (event.key === "ArrowRight") document.querySelector(".next")?.click();
    if (event.key === "ArrowLeft") document.querySelector(".prev")?.click();
});
