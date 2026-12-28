------------------------------ MODULE Recheck ------------------------------
(* The model of src/hypo_harness/recheck.py and results.py: two processes     *)
(* test one hypothesis. One action is one call through a port, so a process   *)
(* can die between any two of them. A result is a row with a number; row 1 is *)
(* the result the hypothesis had before.                                      *)
EXTENDS Naturals

CONSTANTS
  Procs, Rows,
  MaxCrash,     \* how often a process may die
  MaxLose,      \* how often the lock may be lost while its holder goes on (a broken connection to PostgreSQL)
  (* The protections. TRUE is the code; the gate switches each one off to see that a rule needs it. *)
  Excl,         \* RunLock.acquire: refused while another one holds it
  Reap,         \* Results.begin: a RUNNING row that is there becomes FAILED
  Fence         \* Results.finish and fail: only a row that is still RUNNING ends

VARIABLES
  holder,       \* who has the lock, or "nobody"
  row,          \* number -> none, RUNNING, DONE, FAILED
  shown,        \* the number of the result that the hypothesis shows
  at,           \* process -> idle, locked, running, ended
  mine,         \* process -> the number of its row
  crashes, losses

vars == <<holder, row, shown, at, mine, crashes, losses>>

Init ==
  /\ holder = "nobody"
  /\ row = [n \in Rows |-> IF n = 1 THEN "DONE" ELSE "none"]
  /\ shown = 1
  /\ at = [p \in Procs |-> "idle"]
  /\ mine = [p \in Procs |-> 0]
  /\ crashes = 0
  /\ losses = 0

(* sqlite_backend.py and postgres_backend.py:RunLock.acquire *)
Lock(p) ==
  /\ at[p] = "idle" /\ (Excl => holder = "nobody")
  /\ holder' = p
  /\ at' = [at EXCEPT ![p] = "locked"]
  /\ UNCHANGED <<row, shown, mine, crashes, losses>>

Reaped(r) == IF Reap THEN [n \in Rows |-> IF r[n] = "RUNNING" THEN "FAILED" ELSE r[n]] ELSE r
Free(n) == row[n] = "none" /\ \A m \in Rows : m < n => row[m] # "none"

(* results.py:Results.begin, one transaction: what was stopped is failed, a new row runs *)
Begin(p, n) ==
  /\ at[p] = "locked" /\ Free(n)
  /\ row' = [Reaped(row) EXCEPT ![n] = "RUNNING"]
  /\ mine' = [mine EXCEPT ![p] = n]
  /\ at' = [at EXCEPT ![p] = "running"]
  /\ UNCHANGED <<holder, shown, crashes, losses>>

MayEnd(p) == Fence => row[mine[p]] = "RUNNING"
Largest(r) == CHOOSE n \in Rows : r[n] = "DONE" /\ \A m \in Rows : r[m] = "DONE" => m <= n

(* results.py:Results.finish, one transaction: the row is DONE and the hypothesis shows the last DONE row *)
Finish(p) ==
  /\ at[p] = "running"
  /\ row' = IF MayEnd(p) THEN [row EXCEPT ![mine[p]] = "DONE"] ELSE row
  /\ shown' = Largest(row')
  /\ at' = [at EXCEPT ![p] = "ended"]
  /\ UNCHANGED <<holder, mine, crashes, losses>>

(* results.py:Results.fail *)
Fail(p) ==
  /\ at[p] = "running"
  /\ row' = IF MayEnd(p) THEN [row EXCEPT ![mine[p]] = "FAILED"] ELSE row
  /\ at' = [at EXCEPT ![p] = "ended"]
  /\ UNCHANGED <<holder, shown, mine, crashes, losses>>

Freed(p) == IF holder = p THEN "nobody" ELSE holder

(* RunLock.release; also when nothing had to run *)
Release(p) ==
  /\ at[p] \in {"locked", "ended"}
  /\ holder' = Freed(p)
  /\ at' = [at EXCEPT ![p] = "idle"]
  /\ mine' = [mine EXCEPT ![p] = 0]
  /\ UNCHANGED <<row, shown, crashes, losses>>

(* The process is gone; the system frees its lock. *)
Crash(p) ==
  /\ at[p] # "idle" /\ crashes < MaxCrash
  /\ crashes' = crashes + 1
  /\ holder' = Freed(p)
  /\ at' = [at EXCEPT ![p] = "idle"]
  /\ mine' = [mine EXCEPT ![p] = 0]
  /\ UNCHANGED <<row, shown, losses>>

(* The lock is lost, and its holder does not know. *)
Lose(p) ==
  /\ holder = p /\ at[p] = "running" /\ losses < MaxLose
  /\ losses' = losses + 1
  /\ holder' = "nobody"
  /\ UNCHANGED <<row, shown, at, mine, crashes>>

Next ==
  \/ \E p \in Procs : Lock(p)
  \/ \E p \in Procs, n \in Rows : Begin(p, n)
  \/ \E p \in Procs : Finish(p)
  \/ \E p \in Procs : Fail(p)
  \/ \E p \in Procs : Release(p)
  \/ \E p \in Procs : Crash(p)
  \/ \E p \in Procs : Lose(p)

Spec == Init /\ [][Next]_vars
=============================================================================
