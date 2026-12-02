(() => {
  "use strict";

  const profileId = "BEI2qi8AAAAJ";
  const profileUrl = `https://scholar.google.com/citations?user=${profileId}&hl=en`;
  const normalize = (title) => title.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
  const dateLabel = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date.toLocaleDateString("en-US", {
      year: "numeric", month: "short", day: "numeric", timeZone: "Asia/Shanghai"
    });
  };
  const scholarUrl = (value) => {
    try {
      const url = new URL(value);
      return url.protocol === "https:" && url.hostname === "scholar.google.com" ? url.href : profileUrl;
    } catch {
      return profileUrl;
    }
  };

  async function updateCitations() {
    try {
      const response = await fetch("assets/scholar-citations.json", { cache: "no-cache" });
      if (!response.ok) throw new Error(`Citation cache: HTTP ${response.status}`);
      const data = await response.json();
      if (data.profile_id !== profileId || !data.papers || Array.isArray(data.papers)) {
        throw new Error("Invalid citation cache");
      }
      const papers = Object.values(data.papers).filter((paper) => paper && typeof paper.title === "string");
      document.querySelectorAll(".pub-item").forEach((item) => {
        const titleElement = item.querySelector(".pub-title");
        if (!titleElement) return;
        const titleCopy = titleElement.cloneNode(true);
        titleCopy.querySelectorAll(".badge").forEach((badge) => badge.remove());
        const title = item.dataset.scholarTitle || titleCopy.textContent.trim();
        const matches = papers.filter((paper) => normalize(paper.title) === normalize(title));
        const paper = data.papers[item.dataset.scholarId] || (matches.length === 1 ? matches[0] : null);
        if (!paper || !Number.isSafeInteger(paper.citations) || paper.citations < 0) return;

        let links = item.querySelector(".pub-links");
        if (!links) {
          links = document.createElement("div");
          links.className = "pub-links";
          item.append(links);
        }
        let link = links.querySelector(".citation-link");
        if (!link) {
          link = document.createElement("a");
          link.className = "citation-link";
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          links.append(link);
        }
        const count = paper.citations.toLocaleString("en-US");
        const estimated = paper.estimated === true;
        link.textContent = `Citations: ${count}`;
        link.href = scholarUrl(paper.cited_by_url || paper.url);
        const updated = dateLabel(paper.updated_at);
        link.title = `Google Scholar${updated ? ` · Updated ${updated}` : ""}${estimated ? " · Includes citations that Scholar marks as potentially unmatched" : ""}`;
        link.setAttribute("aria-label", `${count} Google Scholar citations${estimated ? " (estimated)" : ""} for ${title}`);
      });
      const updated = dateLabel(data.updated_at);
      const note = document.getElementById("citations-updated");
      if (note && updated) note.textContent = `Citation counts updated ${updated}.`;
    } catch (error) {
      // Keep the last verified counts embedded in the HTML if the cache is unavailable.
      console.warn("Google Scholar citation update unavailable:", error.message);
    }
  }

  updateCitations();
})();
