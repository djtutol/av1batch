# Duplicate videos

Read this when the user asks to find or remove duplicate videos, or to run with `--delete-dups`.

1. Run `python3 <script> "<root>" --find-dups` first. It only writes the report `<root>/.av1batch/duplicates.tsv` with these columns: kind, md5, size, keep, duplicate, result. It can run alongside a run in progress.
2. Show the user the report: which copy is kept and which one would go. Rows marked `unconfirmed` (same name and size, different bytes) are never deleted automatically. Ask the user which copy to keep.
3. Delete only after the user confirms, by running the normal command with `--delete-dups` added. It deletes the duplicate copies at run start; their rows in `state.tsv` get the status `dup_deleted`.
