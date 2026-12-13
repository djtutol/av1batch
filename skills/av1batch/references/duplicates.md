# Duplicate videos

Read this when the user asks to find or remove duplicate videos, or to run with `--delete-dups`.

1. Run `python3 <script> "<root>" --find-dups` first. It changes no video. In `<root>/.av1batch/` it writes the report `duplicates.tsv` and a hash cache (`hash_cache.json`). It does not hold the root's lock, so it can run alongside a run in progress.
   - Exception, checked once when the search starts: when the report lists deleted copies (`deleted` in the result column), the search takes the root's lock for an instant (the lock file is in the system's temp folder) to see whether another run is working on the root. If one is, or the report cannot be read, or the lock cannot be checked (an error opening, locking or letting go of the lock file), it stops with exit code 1, saying which it was, and leaves the report as it is. Search again after that run ends.
   - A conversion started in that instant ends with "Another av1batch run is already working on …"; run it again. `--try` takes no lock, so this never stops it.
   - The check is made only at the start. A `--delete-dups` run that starts deleting after the search has started can still have its report rewritten when the search ends; what it deleted stays recorded in `state.tsv` and `av1batch.log` (step 3).
   - A report made during a conversion is provisional. To decide on deleting, use a report from a new search after the conversion ends (a new search rewrites `duplicates.tsv`).
   - Report columns: kind, md5, size_gb, keep, duplicate, result.
2. Show the user the report: which copy is kept and which one would go. Ask the user which copy to keep.
   - The search leaves out the videos a folder run leaves out as kept originals (under this run's `--backup-dir` and `--archive-dir`, at paths `originals.tsv` gives as where an original is kept or archived to, and junction or link paths to them; not when `--backup-dir` or `--archive-dir` is the root itself or a folder above it: plain input under the root is then searched). Such an original is not listed as a copy. A search whose root is an earlier backup or archive folder reads that folder's own `.av1batch/originals.tsv`, not the parent root's, so its originals can be listed there. When two conversions of the same original are compared (`converted`), an output `state.tsv` finds in such a place is not compared or deleted.
   - An earlier backup or archive folder in the root that the record does not point to (no `originals.tsv`, the root moved or renamed since) is searched: its original can be listed and deleted as a `same` copy of another file. Before `--delete-dups`, ask the user whether the root holds such a folder and have them move it outside the root.
   - Rows marked `unconfirmed` are never deleted automatically. Their last column says why: the content differs, or an original or output was not found.
3. Delete only after the user confirms, by running the normal command with `--delete-dups` added. It deletes the duplicate copies at run start; their rows in `state.tsv` get the status `dup_deleted`.
   - What was deleted and what was kept stays recorded in two files that are only appended to, also after a later search rewrites `duplicates.tsv`:
     - `state.tsv`: a `dup_deleted` row for each deleted copy, with its size and the note `same as <kept copy>`.
     - `av1batch.log`: `dup: deleted <copy> (same as <kept copy>)`, and `dup: kept <copy> ...` with the reason for a copy that was left.
