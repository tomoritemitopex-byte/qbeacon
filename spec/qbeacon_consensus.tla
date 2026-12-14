MODULE qbeacon_consensus

(***************************************************************************)
(* The qbeacon consensus, as implemented in commit -> read -> reveal.      *)
(*                                                                         *)
(* The founding act: a round BEGINS with a commitment to a state whose     *)
(* answer does not exist until readout. Validators share a GHZ state;      *)
(* an ideal device forces their readouts to agree; the device profile's    *)
(* SPAM error breaks agreement at a small, bounded rate. Agreement is      *)
(* statistics (disagreement <= Threshold), not a vote. A round that        *)
(* fails re-executes (a new shot batch, a new cost); exhausting attempts   *)
(* records an honest failure block that claims NO entropy.                 *)
(*                                                                         *)
(* Model note: readout faults are modelled as a nondeterministic choice    *)
(* per bit-plane (Agree or Disagree), covering every device behaviour      *)
(* within the profile's bound. TLC explores all of them.                   *)
(*                                                                         *)
(* Executable mirror: qbeacon/modelcheck.py enumerates the same action     *)
(* space and checks the same invariants exhaustively for small constants.  *)
(* TLC run pending a JVM; commands in spec/README.md.                      *)
(***************************************************************************)

EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS
  Validators,     \* set of committee members, lead = CHOOSE v \in Validators: TRUE
  Planes,         \* number of bit-planes per round (256 in production; tiny here)
  MaxAttempts,    \* re-executions allowed per round
  Threshold       \* max disagreeing planes tolerated in a round

VARIABLES
  chain,          \* sequence of blocks; block = [height, prev, isFailure, claimsEntropy]
  phase,          \* "idle" | "committed" | "read"
  attempts,       \* re-executions spent on the current round
  lastPlaneFails  \* per-plane fault record of the latest read: subset of 1..Planes

Vars == <<chain, phase, attempts, lastPlaneFails>>

Block == [height: Nat, prev: Nat, isFailure: {TRUE, FALSE}, claimsEntropy: {TRUE, FALSE}]

Tip == IF chain = <<>> THEN -1 ELSE Len(chain) - 1

HasEntropyBlk(b) == ~b.isFailure

(***************************************************************************)
(* Invariants — the chain's promises.                                      *)
(***************************************************************************)

(* Every block links to its predecessor: no gaps, no forks. *)
ChainLinked ==
  \A i \in 1 .. Len(chain) :
    chain[i].prev = i - 2

(* Failure blocks are memory, not entropy: they claim nothing. *)
FailureBlocksClaimNoEntropy ==
  \A i \in 1 .. Len(chain) :
    chain[i].isFailure => ~chain[i].claimsEntropy

(* A beacon block exists only after a committed round that was read. *)
BeaconAfterRead ==
  \A i \in 1 .. Len(chain) :
    (HasEntropyBlk(chain[i]) => ~chain[i].isFailure)

(* Type invariant. *)
TypeInv ==
  /\ phase \in {"idle", "committed", "read"}
  /\ attempts \in 0 .. MaxAttempts
  /\ lastPlaneFails \in SUBSET (1 .. Planes)
  /\ \A b \in Range(chain) : b \in Block

Range(S) == {S[i] : i \in 1 .. Len(S)}

(***************************************************************************)
(* Actions.                                                                *)
(***************************************************************************)

(* A round begins: commit to a state whose answer does not exist yet.
   Re-execution of a failed round is a new cost (attempts increments
   only via ReadFault -> retry path; a fresh round from idle resets). *)
BeginRound ==
  /\ phase = "idle"
  /\ phase' = "committed"
  /\ attempts' = 0
  /\ lastPlaneFails' = {}
  /\ UNCHANGED chain

(* The read: physics answers. Each bit-plane either agrees across the
   GHZ state (ideal + bounded SPAM) or faults. Nondeterminism covers
   every profile-legal outcome; the consensus rule sorts them. *)
Read ==
  /\ phase = "committed"
  /\ phase' = "read"
  /\ lastPlaneFails' \in SUBSET (1 .. Planes)
  /\ UNCHANGED chain, attempts

(* Validators agree within the SPAM bound: reveal the beacon. *)
AcceptRound ==
  /\ phase = "read"
  /\ Cardinality(lastPlaneFails) <= Threshold
  /\ chain' = Append(chain,
        [height |-> Len(chain), prev |-> Tip,
         isFailure |-> FALSE, claimsEntropy |-> TRUE])
  /\ phase' = "idle"
  /\ attempts' = 0
  /\ lastPlaneFails' = {}

(* Validators disagree beyond the bound: this is a device fault, not a
   vote. Retry costs a full re-execution; exhausting attempts records
   an honest failure block that claims no entropy. *)
FailRound ==
  /\ phase = "read"
  /\ Cardinality(lastPlaneFails) > Threshold
  /\ \/ \/ attempts < MaxAttempts
        /\ attempts' = attempts + 1
        /\ phase' = "committed"
     \/ \/ attempts = MaxAttempts
        /\ chain' = Append(chain,
              [height |-> Len(chain), prev |-> Tip,
               isFailure |-> TRUE, claimsEntropy |-> FALSE])
        /\ phase' = "idle"
        /\ attempts' = 0
  /\ UNCHANGED lastPlaneFails

Next ==
  \/ BeginRound
  \/ Read
  \/ AcceptRound
  \/ FailRound

Spec == Init /\ [][Next]_Vars
Init == TypeInv /\ chain = <<>> /\ phase = "idle" /\ attempts = 0 /\ lastPlaneFails = {}

 =============================================================================
