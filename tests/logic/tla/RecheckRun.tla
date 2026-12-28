----------------------------- MODULE RecheckRun -----------------------------
(* Is a recorded run of the real code a behaviour of the model? Every line of *)
(* the file named by RUN must be one action with the recorded values. The     *)
(* gate reads the two messages of Judge: keep their words.                    *)
EXTENDS RecheckRules, Sequences, TLC, TLCExt, Json, IOUtils

Run == ndJsonDeserialize(IOEnv.RUN)
VARIABLE line
E == Run[line]
Is(name) == line <= Len(Run) /\ E.event = name

Logged ==
  \/ Is("lock") /\ E.ok /\ Lock(E.process)
  \/ Is("lock") /\ ~E.ok /\ holder # "nobody" /\ UNCHANGED vars
  \/ Is("begin") /\ Begin(E.process, E.number)
  \/ Is("finish") /\ mine[E.process] = E.number /\ E.ok = MayEnd(E.process) /\ Finish(E.process) /\ E.shown = shown'
  \/ Is("fail") /\ mine[E.process] = E.number /\ E.ok = MayEnd(E.process) /\ Fail(E.process)
  \/ Is("release") /\ Release(E.process)
  \/ Is("lose") /\ Lose(E.process)
  \/ Is("crash") /\ (Crash(E.process) \/ (at[E.process] = "idle" /\ UNCHANGED vars))

RunSpec == Init /\ line = 1 /\ [][Logged /\ line' = line + 1]_<<vars, line>>

Judge ==
  LET taken == TLCGet("stats").diameter - 1 IN
  IF taken = Len(Run) THEN PrintT("RUN ACCEPTED, events " \o ToString(taken))
  ELSE PrintT("RUN REFUSED at event " \o ToString(taken + 1) \o ": " \o ToString(Run[taken + 1]))
=============================================================================
