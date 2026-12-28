---------------------------- MODULE RecheckRules ----------------------------
(* What a recheck promises when a process dies or two run: issue HPH-05.       *)
(* Statements only.                                                          *)
EXTENDS Recheck

(* REC-1: a result that has ended never changes. *)
REC_1 == [][\A n \in Rows : row[n] \in {"DONE", "FAILED"} => row'[n] = row[n]]_vars

(* REC-4: the hypothesis shows the last result that ended well, and what was stopped does not stay RUNNING beside a new test. *)
REC_4 ==
  /\ row[shown] = "DONE"
  /\ \A n \in Rows : row[n] = "DONE" => n <= shown
  /\ \A n \in Rows, m \in Rows : (row[n] = "RUNNING" /\ row[m] = "RUNNING") => n = m

(* REC-7: while no lock was lost, one process at most is testing. *)
REC_7 == losses = 0 => \A p \in Procs, q \in Procs : (at[p] = "running" /\ at[q] = "running") => p = q
=============================================================================
