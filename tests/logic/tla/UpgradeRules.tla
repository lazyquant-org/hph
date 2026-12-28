---------------------------- MODULE UpgradeRules ----------------------------
(* What opening a database of an older version promises: issue HPH-04.         *)
(* Statements only.                                                          *)
EXTENDS Upgrade

(* HPH-R1: a changed file has a copy of the old one beside it, and no copy with a final name is anything but the whole old file. *)
HPH_R1 == (file = "new" => "old" \in copies) /\ copies \subseteq {"old"}

(* HPH-R1: whatever dies, the file is complete for the new version sooner or later. *)
HPH_R1_ENDS == <>(file = "new")
=============================================================================
