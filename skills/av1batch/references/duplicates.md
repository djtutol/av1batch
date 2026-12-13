# Duplicate videos

Read this when the user asks to find or remove duplicate videos, or to run with `--delete-dups`.

1. Run `python3 <script> "<root>" --find-dups` first. It changes no video. It writes only in `<root>/.av1batch/`: the report `duplicates.tsv` and a hash cache (`hash_cache.json`). It takes no lock, so it can run alongside a run in progress.
   - Exception: when the report lists deleted copies (`deleted` in the result column) and another run is working on the root, the search stops with exit code 1 and leaves the report as it is. Search again after that run ends.
   - A report made during a conversion is provisional. To decide on deleting, use a report from a new search after the conversion ends (a new search rewrites `duplicates.tsv`).
   - Report columns: kind, md5, size_gb, keep, duplicate, result.
2. Show the user the report: which copy is kept and which one would go. Ask the user which copy to keep.
   - Rows marked `unconfirmed` are never deleted automatically. Their last column says why: the content differs, or an original or output was not found.
3. Delete only after the user confirms, by running the normal command with `--delete-dups` added. It deletes the duplicate copies at run start; their rows in `state.tsv` get the status `dup_deleted`.
   - What was deleted and what was kept stays recorded in two files that are only appended to, also after a later search rewrites `duplicates.tsv`:
     - `state.tsv`: a `dup_deleted` row for each deleted copy, with its size and the note `same as <kept copy>`.
     - `av1batch.log`: `dup: deleted <copy> (same as <kept copy>)`, and `dup: kept <copy> ...` with the reason for a copy that was left.
