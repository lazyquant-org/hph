------------------------------ MODULE Upgrade ------------------------------
(* The model of src/hypo_harness/sqlite_backend.py:upgrade: processes open    *)
(* one file of an older version. One action is one step of SqliteFile, so a   *)
(* process can die between any two of them. A change is seen by nobody before *)
(* its commit.                                                                *)
EXTENDS Naturals

CONSTANTS
  Procs, MaxCrash,
  (* The protection. TRUE is the code; the gate switches it off to see that the rule needs it. *)
  Look          \* SqliteFile.lock: who gets the lock looks again if something is missing

VARIABLES
  holder,       \* who has the write lock, or "nobody"
  file,         \* old, new: what everybody sees
  partial,      \* none, part, or the content of the unfinished copy
  copies,       \* the content of each copy with its final name
  at,           \* process -> idle, locked, copied, published, changed, complete, closed
  crashes

vars == <<holder, file, partial, copies, at, crashes>>

Init ==
  /\ holder = "nobody" /\ file = "old" /\ partial = "none" /\ copies = {}
  /\ at = [p \in Procs |-> "idle"]
  /\ crashes = 0

(* SqliteFile.lock; what it finds missing decides what comes next *)
Lock(p) ==
  /\ at[p] = "idle" /\ holder = "nobody"
  /\ holder' = p
  /\ at' = [at EXCEPT ![p] = IF Look /\ file = "new" THEN "complete" ELSE "locked"]
  /\ UNCHANGED <<file, partial, copies, crashes>>

(* SqliteFile.copy, under the lock *)
Copy(p) ==
  /\ at[p] = "locked"
  /\ partial' = file
  /\ at' = [at EXCEPT ![p] = "copied"]
  /\ UNCHANGED <<holder, file, copies, crashes>>

(* SqliteFile.publish *)
Publish(p) ==
  /\ at[p] = "copied"
  /\ copies' = copies \cup {partial}
  /\ partial' = "none"
  /\ at' = [at EXCEPT ![p] = "published"]
  /\ UNCHANGED <<holder, file, crashes>>

(* SqliteFile.change: inside the open transaction *)
Change(p) ==
  /\ at[p] = "published"
  /\ at' = [at EXCEPT ![p] = "changed"]
  /\ UNCHANGED <<holder, file, partial, copies, crashes>>

(* SqliteFile.commit *)
Commit(p) ==
  /\ at[p] = "changed"
  /\ file' = "new"
  /\ holder' = "nobody"
  /\ at' = [at EXCEPT ![p] = "complete"]
  /\ UNCHANGED <<partial, copies, crashes>>

(* SqliteFile.close *)
Close(p) ==
  /\ at[p] = "complete"
  /\ holder' = IF holder = p THEN "nobody" ELSE holder
  /\ at' = [at EXCEPT ![p] = "closed"]
  /\ UNCHANGED <<file, partial, copies, crashes>>

(* The process is gone: SQLite takes its open transaction back. In the middle of a copy, a part of it stays. Somebody opens the file again. *)
Crash(p) ==
  /\ at[p] \notin {"idle", "closed"} /\ crashes < MaxCrash
  /\ crashes' = crashes + 1
  /\ holder' = IF holder = p THEN "nobody" ELSE holder
  /\ at' = [at EXCEPT ![p] = "idle"]
  /\ partial' \in (IF at[p] = "locked" THEN {partial, "part"} ELSE {partial})
  /\ UNCHANGED <<file, copies>>

Next ==
  \E p \in Procs : Lock(p) \/ Copy(p) \/ Publish(p) \/ Change(p) \/ Commit(p) \/ Close(p) \/ Crash(p)

(* What must happen sooner or later; a crash need not. *)
Fair == \A p \in Procs : SF_vars(Lock(p)) /\ WF_vars(Copy(p)) /\ WF_vars(Publish(p)) /\ WF_vars(Change(p)) /\ WF_vars(Commit(p)) /\ WF_vars(Close(p))

Spec == Init /\ [][Next]_vars /\ Fair
=============================================================================
