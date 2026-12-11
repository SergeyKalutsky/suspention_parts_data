const sections = document.querySelector("#article-tables");
const nav = document.querySelector("#article-nav");
const sourceList = document.querySelector("#source-list");
const loadStatus = document.querySelector("#load-status");
const sourceNumbers = new Map();
const statuses = {
    candidate: "Reported", confirmed: "Confirmed", rejected: "Rejected", needs_review: "Needs review",
};
const relationships = {
    direct_replacement: "Direct replacement", fits_assembly: "Fits assembly",
    supersedes: "Supersedes", superseded_by: "Superseded by", search_alias: "Search alias",
    unspecified: "Relationship pending",
};

function node(tag, value = "", className = "") {
    const element = document.createElement(tag);
    element.textContent = value;
    if (className) element.className = className;
    return element;
}

function href(value, target) {
    const link = node("a", value);
    link.href = target;
    return link;
}

function text(value) {
    return typeof value === "string" ? value : JSON.stringify(value);
}

function cite(evidence) {
    const key = JSON.stringify([evidence.origin, evidence.location, evidence.revision, evidence.locator, evidence.raw]);
    if (!sourceNumbers.has(key)) {
        const number = sourceNumbers.size + 1;
        sourceNumbers.set(key, number);
        const item = node("li");
        item.id = "source-" + number;
        item.append(node("strong", evidence.origin), node("p", evidence.location + " · " + evidence.locator, "muted"));
        item.append(node("p", text(evidence.raw), "raw-value"));
        sourceList.append(item);
    }
    const number = sourceNumbers.get(key);
    const link = href("[" + number + "]", "#source-" + number);
    link.title = evidence.origin;
    return link;
}

function reviewCell(record) {
    const cell = node("td");
    const status = node("span", statuses[record.status], "status " + record.status);
    cell.append(status, node("span", "#" + record.id, "claim-id"));
    if (record.note) cell.append(node("span", record.reviewer + " · " + record.note, "row-note muted"));
    return cell;
}

function qualifiers(record) {
    return Object.entries(record.qualifiers).map(([field, value]) => field.replaceAll("_", " ") + " " + text(value)).join(" · ");
}

function citations(records, { markFactory = false } = {}) {
    const cell = node("td", "", "citations");
    const links = new Map(records.flatMap((record) => record.evidence).map((evidence) => {
        const link = cite(evidence);
        const number = link.textContent;
        if (markFactory && evidence.location.startsWith("data/source/")) {
            link.textContent = number.slice(0, -1) + "F]";
        }
        return [number, link];
    }));
    cell.append(...links.values());
    return cell;
}

function tableSection(id, label, headers, rows, empty) {
    const section = node("section", "", "data-section");
    section.id = id;
    section.append(node("h2", label));
    nav.append(href(label, "#" + id));
    if (!rows.length) {
        section.append(node("p", empty, "muted empty"));
    } else {
        const wrap = node("div", "", "table-wrap");
        const table = node("table");
        const header = node("tr");
        for (const label of headers) {
            const cell = node("th", label);
            cell.scope = "col";
            header.append(cell);
        }
        const head = node("thead");
        head.append(header);
        const body = node("tbody");
        body.append(...rows.map((cells) => {
            const row = node("tr");
            row.append(...cells);
            return row;
        }));
        table.append(head, body);
        wrap.append(table);
        section.append(wrap);
    }
    sections.append(section);
}

function rankCrosses(groups) {
    return groups.map((group) => ({
        group,
        sourceCount: new Set(group.flatMap((claim) => claim.evidence.map((evidence) => evidence.origin))).size,
    })).sort((a, b) => b.sourceCount - a.sourceCount);
}

function crossRows(groups) {
    return rankCrosses(groups).map(({ group, sourceCount }) => {
        const record = group.find((claim) => claim.brand.trim()) || group[0];
        const number = node("td", record.number, "cross-number");
        if (record.kind === "oe_text") number.append(node("span", "Unparsed source text", "row-note muted"));
        const relationship = node("td");
        const descriptions = new Set(group.map((claim) =>
            [relationships[claim.relationship], qualifiers(claim)].filter(Boolean).join(" · ") || "—"));
        for (const description of descriptions) relationship.append(node("div", description));
        const byDecision = new Map();
        for (const claim of group) {
            const key = JSON.stringify([claim.status, claim.reviewer, claim.note]);
            if (!byDecision.has(key)) byDecision.set(key, []);
            byDecision.get(key).push(claim);
        }
        const review = node("td");
        for (const [first, ...others] of byDecision.values()) {
            const decision = node("div");
            const content = reviewCell(first);
            for (const claim of others) content.append(node("span", "#" + claim.id, "claim-id"));
            decision.append(...content.childNodes);
            review.append(decision);
        }
        const sources = citations(group, { markFactory: true });
        if (sourceCount) {
            sources.append(node("span", sourceCount + (sourceCount === 1 ? " source" : " sources"), "row-note muted"));
        }
        return [node("td", record.brand || "—"), number, relationship, review, sources];
    });
}

function applicationRows(records) {
    const rows = new Map();
    for (const record of records) {
        const evidence = record.evidence[0];
        const cell = evidence?.locator.match(/^(.+)![A-Z]+(\d+)$/);
        const key = cell && record.evidence.length === 1
            ? JSON.stringify([evidence.location, evidence.revision, cell[1], cell[2], record.status, record.note])
            : record.id;
        if (!rows.has(key)) rows.set(key, []);
        rows.get(key).push(record);
    }
    return Array.from(rows.values(), (group) => {
        const application = node("td", "", "application-value");
        for (const record of group) {
            const line = node("div", "", "application-line");
            line.append(node("strong", record.field || "Application"), node("span", record.value));
            const restrictions = qualifiers(record);
            if (restrictions) line.append(node("span", restrictions, "row-note muted"));
            application.append(line);
        }
        const review = reviewCell(group[0]);
        for (const record of group.slice(1)) review.append(node("span", "#" + record.id, "claim-id"));
        return [application, review, citations(group)];
    });
}

const photoViewer = document.querySelector("#photo-viewer");
const viewerImage = document.querySelector("#viewer-image");
const viewerCaption = document.querySelector("#viewer-caption");
const viewerCounter = document.querySelector("#photo-counter");
let photoGallery = [];
let currentPhoto = 0;
let photoArticleCode = "";

function showPhoto(index) {
    currentPhoto = (index + photoGallery.length) % photoGallery.length;
    const photo = photoGallery[currentPhoto];
    viewerImage.alt = photo.scope + " image for " + photoArticleCode;
    viewerImage.src = "/photos/" + photo.photo_id;
    viewerCaption.replaceChildren(
        node("span", photo.origin + " · " + photo.scope),
        node("span", photo.location + " · " + photo.locator, "row-note muted"),
    );
    viewerCounter.textContent = (currentPhoto + 1) + " of " + photoGallery.length;
}

document.querySelector("#photo-close").addEventListener("click", () => photoViewer.close());
document.querySelector("#photo-prev").addEventListener("click", () => showPhoto(currentPhoto - 1));
document.querySelector("#photo-next").addEventListener("click", () => showPhoto(currentPhoto + 1));
photoViewer.addEventListener("keydown", (event) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (step && photoGallery.length > 1) {
        event.preventDefault();
        showPhoto(currentPhoto + step);
    }
});

function photoCard(photo, gsCode, index) {
    const figure = node("figure", "", "photo");
    const trigger = node("button", "", "photo-trigger");
    trigger.type = "button";
    trigger.setAttribute("aria-label", "View image: " + photo.scope);
    trigger.addEventListener("click", () => {
        showPhoto(index);
        photoViewer.showModal();
    });
    const image = node("img");
    image.src = "/photos/" + photo.photo_id;
    image.alt = photo.scope + " image for " + gsCode;
    if (index > 0) image.loading = "lazy";
    trigger.append(image);
    const caption = node("figcaption", photo.origin + " · " + photo.scope);
    caption.append(node("span", photo.location + " · " + photo.locator, "row-note muted"));
    figure.append(trigger, caption);
    return figure;
}

function summaryCrosses(groups, limit) {
    const usable = groups.map((group) => group.filter((claim) => claim.kind !== "oe_text" && claim.status !== "rejected"))
        .filter((group) => group.length);
    const ranked = rankCrosses(usable).map(({ group, sourceCount }) => ({
        group, sourceCount, confirmed: group.some((claim) => claim.status === "confirmed"),
    })).sort((a, b) => Number(b.confirmed) - Number(a.confirmed));
    const lines = ranked.slice(0, limit).map(({ group, sourceCount }) => {
        const branded = group.find((claim) => claim.brand.trim());
        const number = branded?.number || group[0].number;
        const brand = branded?.brand ? branded.brand + " " : "";
        const decisions = new Set(group.map((claim) => {
            const relationship = relationships[claim.relationship];
            const status = claim.status === "candidate" ? "Candidate" : statuses[claim.status];
            return [status, relationship, qualifiers(claim)].filter(Boolean).join(" · ");
        }));
        return "- " + brand + number + " (" + sourceCount + (sourceCount === 1 ? " source; " : " sources; ")
            + [...decisions].join(" / ") + ")";
    });
    if (ranked.length > limit) lines.push("Showing " + limit + " of " + ranked.length + " entries.");
    return lines.join("\n") || "None recorded.";
}

function summaryFitment(applications) {
    const available = applications.filter((claim) => claim.status !== "rejected");
    const descriptions = available.filter((claim) => !["Chassis", "Model year"].includes(claim.field));
    const ranked = (descriptions.length ? descriptions : available).sort((a, b) =>
        Number(b.status === "confirmed") - Number(a.status === "confirmed")
        || Number(b.field === "Factory application") - Number(a.field === "Factory application"));
    const unique = new Map();
    for (const claim of ranked) {
        const value = claim.value.replace(/\s+/g, " ").trim();
        if (!unique.has(value.toLowerCase())) unique.set(value.toLowerCase(), "- " + value + " (" + statuses[claim.status] + ")");
    }
    const lines = [...unique.values()].slice(0, 5);
    if (unique.size > 5) lines.push("Showing 5 of " + unique.size + " entries.");
    return lines.join("\n") || "None recorded.";
}

function articleSummary(article, position) {
    const part = article.tech_info.find((claim) =>
        claim.status !== "rejected" && claim.field === "Supplier part type")
        || article.tech_info.find((claim) => claim.status !== "rejected" && claim.field === "Voltage product");
    return [
        "GS article " + article.code,
        "Part: " + article.category + (part ? " · " + part.value : ""),
        "Fitting position: " + (position?.value || "Unavailable"),
        "",
        "Main OE references",
        summaryCrosses(article.original_cross_references, 6),
        "",
        "Aftermarket cross-references",
        summaryCrosses(article.aftermarket_cross_references, 10),
        "",
        "Vehicle application",
        summaryFitment(article.applications),
    ].join("\n");
}

function render(article) {
    document.title = article.code + " · GS Suspension Catalog";
    document.querySelector("#article-code").textContent = article.code;
    document.querySelector("#category").textContent = article.category;
    document.querySelector("#order-row").textContent = "Factory order row " + article.order_row;
    const position = article.tech_info.find((record) => record.field === "Fitting position" && record.status !== "rejected");
    document.querySelector("#article-position").textContent = position?.value || "Fitting position unavailable";
    const copy = document.querySelector("#copy-summary");
    const copyStatus = document.querySelector("#copy-status");
    const copyFallback = document.querySelector("#copy-fallback");
    copy.disabled = false;
    copy.addEventListener("click", async () => {
        const summary = articleSummary(article, position);
        try {
            await navigator.clipboard.writeText(summary);
            copyFallback.hidden = true;
            copyStatus.textContent = "Summary copied.";
        } catch {
            copyFallback.value = summary;
            copyFallback.hidden = false;
            copyFallback.focus();
            copyFallback.select();
            copyStatus.textContent = "Use Ctrl+C or Command+C to copy the selected summary.";
        }
    });

    const primary = document.querySelector("#primary-photo");
    const mainPhoto = article.photos.find((photo) => !photo.scope.startsWith("Voltage cross-reference:"));
    const otherPhotos = article.photos.filter((photo) => photo !== mainPhoto);
    photoArticleCode = article.code;
    photoGallery = mainPhoto ? [mainPhoto, ...otherPhotos] : otherPhotos;
    document.querySelector("#viewer-controls").hidden = photoGallery.length < 2;
    if (mainPhoto) primary.append(photoCard(mainPhoto, article.code, 0));
    else primary.append(node("div", "No product image attached", "photo-missing muted"));
    if (otherPhotos.length) {
        const gallery = document.querySelector("#additional-photos");
        const offset = mainPhoto ? 1 : 0;
        gallery.querySelector(".photo-grid").append(...otherPhotos.map((photo, index) => photoCard(photo, article.code, index + offset)));
        gallery.hidden = false;
        nav.append(href("Images", "#additional-photos"));
    }

    const techRows = [...article.tech_info].sort((a, b) => Number(b.field === "Fitting position") - Number(a.field === "Fitting position"));
    tableSection("tech-info", "TechInfo", ["Field", "Value", "Review", "Source"], techRows.map((record) => {
        const value = node("td", record.value, "raw-value");
        const restrictions = qualifiers(record);
        if (restrictions) value.append(node("span", restrictions, "row-note muted"));
        return [node("td", record.field), value, reviewCell(record), citations([record])];
    }), "No technical data recorded.");
    const crossHeaders = ["Brand", "Number", "Relationship", "Review", "Source"];
    tableSection("original", "Original cross-references", crossHeaders,
        crossRows(article.original_cross_references), "No original cross-references recorded.");
    tableSection("aftermarket", "Aftermarket cross-references", crossHeaders,
        crossRows(article.aftermarket_cross_references), "No aftermarket cross-references recorded.");
    tableSection("application", "Application", ["Reported fitment", "Review", "Source"],
        applicationRows(article.applications), "No application data recorded.");
    if (sourceNumbers.size) {
        document.querySelector("#sources").hidden = false;
        nav.append(href("Sources", "#sources"));
    }
    nav.hidden = false;
    loadStatus.hidden = true;
}

async function load() {
    const code = location.pathname.split("/").pop();
    const query = new URLSearchParams(location.search);
    const back = new URLSearchParams();
    for (const param of ["q", "category", "gap"]) {
        if (query.has(param)) back.set(param, query.get(param));
    }
    document.querySelector("#back").href = back.size ? "/?" + back : "/";
    try {
        const response = await fetch("/api/articles/" + encodeURIComponent(code));
        if (response.status === 404) throw new Error("Article not found.");
        if (!response.ok) throw new Error("Could not load article data.");
        render(await response.json());
    } catch (error) {
        loadStatus.textContent = error.message;
    }
}

load();
