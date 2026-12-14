document.addEventListener("click", event => {
    const close = event.target.closest("[data-close-editor]");
    if (close) return close.closest("dialog").close();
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
    const dialog = trigger.closest("main").querySelector("dialog.editor:not(.review-dialog)");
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
