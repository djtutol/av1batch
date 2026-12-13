# Duplicate videos

Read this when the user asks to find or remove duplicate videos, or to run with `--delete-dups`.

1. Run `python3 <script> "<root>" --find-dups` first. It changes no video. It writes only in `<root>/.av1batch/`: the report `duplicates.tsv` and a hash cache (`hash_cache.json`). It takes no lock, so it can run alongside a run in progress.
   - A report made during a conversion is provisional. To decide on deleting, use a report from a new search after the conversion ends (a new search rewrites `duplicates.tsv`).
   - Report columns: kind, md5, size_gb, keep, duplicate, result.
2. Show the user the report: which copy is kept and which one would go. Ask the user which copy to keep.
   - Rows marked `unconfirmed` are never deleted automatically. Their last column says why: the content differs, or an original or output was not found.
3. Delete only after the user confirms, by running the normal command with `--delete-dups` added. It deletes the duplicate copies at run start; their rows in `state.tsv` get the status `dup_deleted`.
