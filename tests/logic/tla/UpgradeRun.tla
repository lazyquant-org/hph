----------------------------- MODULE UpgradeRun -----------------------------
(* Is a recorded run of the real upgrade a behaviour of the model? Every line *)
(* of the file named by RUN must be one action with the recorded values. The  *)
(* gate reads the two messages of Judge: keep their words.                    *)
EXTENDS UpgradeRules, Sequences, TLC, TLCExt, Json, IOUtils

Run == ndJsonDeserialize(IOEnv.RUN)
VARIABLE line
E == Run[line]
Is(name) == line <= Len(Run) /\ E.event = name

Logged ==
  \/ Is("lock") /\ Lock(E.process) /\ E.missing = (at'[E.process] = "locked")
  \/ Is("copy") /\ Copy(E.process)
  \/ Is("publish") /\ Publish(E.process) /\ E.content \in copies'
  \/ Is("change") /\ Change(E.process) /\ E.seen = file
  \/ Is("commit") /\ Commit(E.process) /\ E.seen = file'
  \/ Is("close") /\ Close(E.process)
  \/ Is("crash") /\ Crash(E.process)

RunSpec == Init /\ line = 1 /\ [][Logged /\ line' = line + 1]_<<vars, line>>

Judge ==
  LET taken == TLCGet("stats").diameter - 1 IN
  IF taken = Len(Run) THEN PrintT("RUN ACCEPTED, events " \o ToString(taken))
  ELSE PrintT("RUN REFUSED at event " \o ToString(taken + 1) \o ": " \o ToString(Run[taken + 1]))
=============================================================================
