When the user requests changes to the catalogue site, check whether its local server is running. If it is live, restart it after testing with the same configuration and verify the updated site responds. Leave a stopped server stopped unless asked to start it.

## Assembly matching and export

- Exclude OE evidence only from `GS repair kits Quotation 0904.XLSX`. Its kits exclude the air spring, dust cover and clamp. Keep its OE cells for audit only and preserve the same numbers when supported independently.
- In Linyi Tianyi's catalogue, “repair kit” on an Air Spring row means the spring itself. Import and match its OE references normally. Never exclude an OE based on the words “repair kit” alone.
- Evaluate each cross-reference separately. If it identifies a complete assembly that contains the component, classify it as an assembly reference. Link it to the parent article when exactly one existing assembly is a confirmed match.
- Keep the reference in **Unlinked** on the component if the parent is missing, multiple assemblies are possible, or the fit is uncertain. Do not reject a reference solely because its parent is unresolved.
- When the correct parent becomes available and the match is clear, move the reference from **Unlinked** to **Assembly** under that parent.
- On export, include linked assembly cross-references only on the main (parent) article. Omit them from the component (part-of article). Keep unlinked references on the component in the export. Preserve the underlying source evidence and review history.
