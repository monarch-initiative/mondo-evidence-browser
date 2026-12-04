// Looking up what an id a curator types names (a form field's browser_lookup), so a
// mistyped id shows the wrong thing, or nothing, before it is sent. Each lookup says
// how to write the id in full and what it names. They are other systems: one that
// cannot be reached says so and the id can still be sent (the service checks its form).

const PUBMED = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi";

export const LOOKUPS = {
  // A paper by its PubMed id (#44): "12345", "pmid 12345" and "PMID:12345" all mean
  // PMID:12345; PubMed's document summary gives its title.
  pubmed: {
    normalise(text) {
      const digits = String(text).trim().match(/^(?:pmid\s*:?\s*)?(\d+)$/i);
      return digits ? `PMID:${digits[1]}` : String(text).trim();
    },
    async find(id) {
      const uid = id.replace(/^PMID:/, "");
      if (!/^\d+$/.test(uid)) return { found: false, text: "Not a PMID: type its number, e.g. 12345." };
      let body;
      try {
        const response = await fetch(`${PUBMED}?db=pubmed&retmode=json&id=${uid}`);
        body = await response.json();
      } catch (error) {
        return { found: null, text: `PubMed could not be reached (${error.message}).` };
      }
      const paper = body?.result?.[uid];
      if (!paper || paper.error || !paper.title) return { found: false, text: "No PubMed paper has this PMID." };
      return { found: true, text: paper.title };
    },
  },
};
