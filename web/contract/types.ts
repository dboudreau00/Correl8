/**
 * Correl8 API contract, version 1. The backend is built to this file, and so is the UI.
 * Owner: backend. Propose a change in a pull request; do not edit it to make a screen easier.
 *
 * Every id is a UUID string. Every time is ISO 8601 in UTC ("2026-12-09T14:05:00Z"). Every day is "2026-12-09".
 * null means "not known" or "not set". It never means zero or false.
 */

// ------------------------------------------------------------------ vocabulary

export type Tlp = "CLEAR" | "GREEN" | "AMBER" | "AMBER_STRICT" | "RED"; // lowest to highest
export type Confidence = "LOW" | "MODERATE" | "HIGH";
export type Reliability = "A" | "B" | "C" | "D" | "E" | "F"; // the source
export type Credibility = "1" | "2" | "3" | "4" | "5" | "6"; // the information
export type Role = "VIEWER" | "ANALYST" | "REVIEWER" | "ADMIN";
export type RestrictedSection = "BEHAVIOUR" | "IDEOLOGY" | "IDENTITY";

export type ProfileKind = "INDIVIDUAL" | "GROUP"; // "Actors" and "Groups" in the menu
export type ProfileStatus = "ACTIVE" | "DORMANT" | "ARRESTED" | "RETIRED" | "UNKNOWN";
export type WorkState = "DRAFT" | "WORKING" | "IN_REVIEW" | "COMPLETE" | "REOPENED";

export type ItemKind = "IMAGE" | "LINK" | "CHAT" | "DUMP" | "DUMP_MATCH" | "FILE" | "TEXT" | "ANALYSIS";
/** What a picture shows of how an actor or a group presents itself. */
export type BrandingKind = "AVATAR" | "LOGO" | "BANNER" | "THREAD" | "ADVERT" | "SITE" | "OTHER";
export type ItemState = "POSSIBLE" | "LINKED" | "SEALED" | "RULED_OUT";
/** On what footing a chat was obtained. Required for every chat. SEIZED and DISCLOSED also need `authority`. */
export type ProvenanceClass = "PARTY" | "OPEN_GROUP" | "SEIZED" | "DISCLOSED" | "LEAKED" | "THIRD_PARTY" | "UNKNOWN";

export type ClaimSection =
  | "OVERVIEW" | "ACTIVITY" | "CAPABILITY" | "GROUPS" | "STYLE"
  | "BEHAVIOUR" | "IDEOLOGY" | "ATTRIBUTION" | "IDENTITY";
export type Stance = "STATED" | "OBSERVED" | "INFERRED";
export type Basis = "DIRECT_OBSERVATION" | "THIRD_PARTY_REPORT" | "ANALYST_INFERENCE" | "SELF_CLAIM" | "LEGAL_PROCESS";

export type EventKind =
  | "ATTACK" | "LEAK" | "SALE" | "DISPUTE" | "BAN" | "ARREST" | "TAKEDOWN" | "REBRAND" | "SPLIT" | "RECRUITMENT"
  | "MEETING" | "OTHER";

export type Purpose = "ACTOR" | "ATTRIBUTION"; // what a version is submitted as
export type ReportType = "WORKING" | "ONE_PAGE" | "ACTOR" | "ATTRIBUTION" | "STIX" | "EVIDENCE_PACK" | "CUSTOM";
export type StyleBand =
  | "INSUFFICIENT_TEXT" | "NO_BACKGROUND" | "INCONSISTENT" | "INCONCLUSIVE" | "CONSISTENT" | "STRONGLY_CONSISTENT";

// ------------------------------------------------------------------ envelope

/** Every failure, whatever the status. `message` and `reasons` are written for the person: show them as they are. */
export interface ApiError {
  error: {
    code:
      | "unauthenticated"      // 401  go to sign-in
      | "password_change"      // 403  the account must choose a new password first
      | "confirm"              // 403  ask for a fresh code, POST /auth/confirm, then repeat the request
      | "bad_code"             // 403  the code was wrong
      | "refused" | "invalid" | "conflict" | "not_found"
      | "third_party_data"     // 409  sealing what may hold other people's data: repeat it with accept_third_party_data
      | "duplicate"            // 409  creating a profile that may already exist; see `similar`
      | "declaration_needed"   // 451  an administrator must declare the content policy before files are accepted
      | "too_many" | "server";
    message: string;
    reasons: string[];
    similar?: ProfileCard[];
    existing?: { id: string; title: string; state: ItemState };   // 409: the item this profile already has
  };
}

export interface Page<T> { rows: T[]; total: number }
export interface PersonRef { id: string; name: string }
export interface ProfileRef { id: string; kind: ProfileKind; display_name: string; classification: Tlp }

// ------------------------------------------------------------------ session

export interface User {
  id: string; name: string; email: string; role: Role; clearance: Tlp;
  sections: RestrictedSection[];      // restricted sections this person may open
  must_change_password: boolean;
  fresh: boolean;                     // a code was entered in the last 15 minutes
  master: boolean;                    // the master administrator: reads the whole ledger. Set from the command line only
}

/** GET /auth/me. Refresh after each change that could move a badge. */
export interface Me {
  user: User;
  counts: { alerts: number; possibles: number; reviews: number; tasks: number; sharing: number };     // sharing: shared profiles with something to decide, or decided and not sent
  sharing: boolean;                        // whether this firm shares with others at all. Off until a master administrator allows it
  notices?: { ledger_broken?: boolean };   // for administrators and reviewers: the last check of the ledger found changes
}

/** GET /meta. Labels for every code above, so the UI never invents wording. */
export interface Meta {
  version: string;
  labels: Record<string, Record<string, string>>;     // labels.status.ACTIVE -> "Active"
  identifier_types: { key: string; label: string; strong: boolean }[];
  relationship_types: { key: string; label: string; inverse: string; sign: -1 | 0 | 1; from: ProfileKind[]; to: ProfileKind[] }[];
  behaviour_dimensions: { key: string; label: string; examples: string }[];
  motivations: { key: string; label: string }[];
  policy: { version: string; possible_days: number; sealed_days: number; report_days: number; stale_claim_days: number; minimum_words: number; sufficient_words: number };
  max_upload_bytes: number;
  files_accepted: boolean;            // false until the declarations are made
  link_capture: boolean;              // false: a link is stored as a reference only
  source_url: string;                 // where the running source is, which the AGPL asks to offer
}

// ------------------------------------------------------------------ profiles

export interface ProfileCard extends ProfileRef {
  status: ProfileStatus; work_state: WorkState;
  aliases: string[];                  // the first five
  alias_count: number;
  roles: string[]; languages: string[]; tags: string[];
  groups: { id: string | null; name: string; role: string }[];   // for a group: its parent or brand ties
  member_count: number | null;        // groups only
  owner: PersonRef;
  completeness: number;               // 0 to 100
  attribution: Confidence | null;     // the weakest mandatory attribution claim, null when nothing is graded
  possibles: number;
  first_seen: string | null; last_seen: string | null; updated_at: string;
  avatar: boolean;                    // GET /profiles/{id}/avatar when true
  match?: string;                     // in search results: why it matched, e.g. "alias forge.b1"
}

export interface Alias { id: string; value: string; note: string }

/** Whose an identifier on a profile is. ACTOR: their own. Everything else is somebody's the actor only dealt with. */
export type HeldBy = "ACTOR" | "EXCHANGE" | "MIXER" | "PAYMENT_SERVICE" | "PERSON" | "OTHER";

export interface Account {
  id: string; type: string; type_label: string; platform: string;
  value: string;                      // as observed
  norm: string;                       // as compared
  strong: boolean;
  control: "CLAIMED" | "OBSERVED" | "CONFIRMED";
  first_seen: string | null; last_seen: string | null; note: string; item_id: string | null;
  held_by: HeldBy; holder: string;    // `strong` is never true of one that is not their own, and it is shared with nobody
  belongs_to: string;                 // in words, such as "Example Exchange, an exchange". Empty for their own
  cluster: string;                    // a label somebody gave to a set of them
  shared_with: ProfileRef[];          // other profiles holding the same identifier as their own
}

/** What a forum showed at one moment. Never changed afterwards: a slip is taken back with a reason. */
export interface ForumSighting {
  id: string; seen_at: string; precision: "TIME" | "DAY"; uid: string; handle: string; url: string;       // as shown, "" when it was not
  status: "ACTIVE" | "BANNED" | "DELETED" | "GONE" | "UNKNOWN"; rank: string; posts: number | null; joined_on: string | null; key_fpr: string; note: string;
  classification: Tlp; counts: boolean;       // counts: it rests on accepted evidence. Otherwise it stays out of versions and reports
  item: { id: string; title: string; kind: ItemKind; state: ItemState } | null; created_by: PersonRef; created_at: string;
}
/** What differs between two sightings, and why somebody holds that it is still one account. */
export interface ForumChange {
  before: string; after: string; from: string; to: string; ordered: boolean;       // ordered: it is known which of the two came first
  what: { name: string; was: string; now: string }[];
  /** Why it is the same account, for these fields and no others. `given` is the grade its author gave, and `confidence` what it counts as: LOW without accepted evidence. */
  link: { id: string; basis: string[]; confidence: Confidence; given: Confidence; reason: string; by: PersonRef; at: string;
    item: { id: string; title: string; kind: ItemKind; state: ItemState } | null } | null;
}
/** One account on one forum, as far as a person here thinks that it is one. None of it says by itself whose it is. */
export interface ForumAccount {
  id: string; forum: string; note: string; created_at: string;
  sightings: ForumSighting[]; changes: ForumChange[];       // newest first
  earlier: number;                    // sightings there are beyond the newest 2,000
  doubts: string[];                   // its weak points, in words. A report prints them too
  remarks: { id: string; reason: string; classification: Tlp; by: PersonRef; at: string }[];       // what is known of this forum's staff
  possible: { profile: ProfileRef; what: string[]; seen_at: string }[];       // seen on the same forum with the same ID or name. A possible, and no more
}
/** One look at the page behind an item. by_person false: Correl8 asked the address once, and knows only how it answered. */
export interface LinkCheck {
  id: number; at: string; result: "THERE" | "CHANGED" | "GONE" | "ANSWERS" | "NO_ANSWER"; by_person: boolean; status: number | null; note: string; by: PersonRef;
}

/** One end of a payment. `profiles` hold it as their own, and `belongs_to` says whose it is where a profile marks it as somebody else's. */
export interface PaymentEnd {
  type: string; type_label: string; value: string; norm: string; profiles: ProfileRef[];
  held_by: HeldBy | null; holder: string; belongs_to: string;
}
/** Value that moved between two identifiers. Either end may be on no profile. It counts once an accepted item supports it. */
export interface Payment {
  id: string; sender: PaymentEnd | null; receiver: PaymentEnd | null;       // at least one of the two
  direction: "OUT" | "IN" | "WITHIN" | null;                                // from this profile's side
  amount: string | null;              // as a string, so that no digit is lost
  asset: string; chain: string; txid: string | null;
  paid_at: string | null; precision: "TIME" | "DAY";
  note: string; classification: Tlp; counts: boolean;
  recorded_on: ProfileRef;            // the profile it rests on the evidence of
  items: { id: string; title: string; kind: ItemKind; state: ItemState }[];  // those this reader may open
  can_write: boolean; created_by: PersonRef; created_at: string;
}
/** POST /profiles/{id}/payments/read. What a pasted text says of one payment, to fill the form. Nothing is kept. */
export interface PaymentDraft {
  sender: (PaymentEnd & { suggested: SuggestedHolder | null }) | null; receiver: (PaymentEnd & { suggested: SuggestedHolder | null }) | null;
  amount: string | null; asset: string; chain: string; txid: string | null; paid_at: string | null; precision: "TIME" | "DAY";
  notes: string[]; recorded: { id: string; profile: ProfileRef }[];          // payments with that transaction id already
}
/** What the words around a pasted value say about whose it is. Offered, never taken for granted. */
export interface SuggestedHolder { held_by: HeldBy; holder: string }

export interface ItemCard {
  id: string; profile_id: string; parent_id: string | null; kind: ItemKind; state: ItemState;
  title: string; excerpt: string; source_url: string | null;
  relevance: Confidence | null; relevance_reason: string;    // "Is this item about this actor?"
  classification: Tlp; pinned: boolean;
  branding: BrandingKind | null;      // pictures only. Set: it belongs on the Branding tab
  processing: "PENDING" | "DONE" | "FAILED"; processing_note: string;
  has_image: boolean;                 // GET /items/{id}/image
  children: number;                   // dump matches under a dump
  identifiers: number;
  sources_shared_with: number;        // other items counted as the same source
  captured_at: string; occurred_at: string | null; sealed_at: string | null;
  retention_until: string | null;     // possibles, ruled-out items, and the original of what was linked as a dump
  purged_at: string | null; integrity_failed: boolean;
  created_by: PersonRef; created_at: string;
  exhibit_ref: string;                // the force's own number for it, "" when it has none
  occurred_offset: number | null;     // minutes east of UTC that occurred_at's time of day was read at. null: only the day is known
  original_deleted: boolean;          // the clock took the file. The hash, the listing and what matched are what is left
}

/** One row of an exhibit's history: its own ledger rows, and those of the reports and packs that carry it. */
export interface CustodyRow extends LedgerRow {
  hash: string;                       // of the ledger row
  report: { id: string; type: ReportType; version: number } | null;     // set on "Included in" and "Downloaded" rows
}

/** What is in the trash: deleted, out of sight everywhere else, and purged on `purge_after` unless it is restored. */
export interface TrashRow extends ItemCard {
  profile: ProfileRef;
  trashed_at: string; trashed_by: PersonRef; trash_reason: string; purge_after: string;
}
export interface TrashPage { rows: TrashRow[]; total: number; days: number; can_purge_now: boolean }

export interface KeyInfo { id: string; active: boolean; present: boolean; files: number; check: string | null; matches: boolean | null }
export interface EvidenceCheck { running: boolean; last: { at: string; by: string; files: number; matched: number; failed: number; unreachable: number } | null }

export interface FoundIdentifier { type: string; type_label: string; value: string; norm: string; strong: boolean; on_profile: boolean; also_on: ProfileRef[] }

export interface Speaker { key: string; name: string; messages: number; first_at: string | null; last_at: string | null; incidental: boolean; profile: ProfileRef | null }

export interface ItemDetail extends ItemCard {
  profile: ProfileRef;
  description: string; text: string; text_truncated: boolean;
  sha256: string; blake3: string; size: number; media_type: string; filename: string | null;
  name_received: string | null;       // the name it came under, when that is not the cleaned `filename`. Hidden characters are written out
  receipt: string;                    // plain text to hand to whoever brought it: name, size, hashes, time, ledger row and its hash
  acquisition: string; provenance_class: ProvenanceClass | null; authority: string | null;
  written_by_subject: boolean;
  can_write: boolean;                 // this reader may judge, edit and seal it
  sealed_by: PersonRef | null; locked_until: string | null;
  found: FoundIdentifier[];
  image: { width: number; height: number; format: string; exif: Record<string, string>; ocr_state: "done" | "unavailable" | "failed" } | null;
  chat: { kind: string; messages: number; notes: string[]; speakers: Speaker[] } | null;
  dump: { files: { path: string; lines: number | null; matches: number | null; note: string }[]; lines: number; matched: number;
          needles: string[]; skipped: string[]; truncated: boolean; original_deleted: boolean } | null;
  checks: LinkCheck[];                // whether the page behind `source_url` was still there, newest first
  used_by: { claim_id: string; label: string; section: ClaimSection; role: "SUPPORTS" | "CONTRADICTS" }[];
  events: { id: string; title: string }[];
  custody: CustodyRow[];              // the newest 100, newest first
  custody_total: number;
  custody_first: CustodyRow[];        // the first 5, oldest first, when there are more than 100: who took it in is always shown
}

export interface ChatMessage { seq: number; speaker_key: string; speaker: string; at: string | null; body: string; reply_to: number | null; incidental: boolean }

export interface ClaimItem { id: string; title: string; kind: ItemKind; state: ItemState; role: "SUPPORTS" | "CONTRADICTS"; note: string;
  original_deleted?: boolean }        // on a live claim: the clock took the file it names

export interface Claim {
  id: string; section: ClaimSection; label: string; value: string; stance: Stance | null; key_judgement: boolean;
  /** null: ungraded. Then reliability, credibility and basis are null too. */
  confidence: Confidence | null; reliability: Reliability | null; credibility: Credibility | null; basis: Basis | null;
  rationale: string;
  graded_by: PersonRef | null; graded_at: string | null;
  second_review: PersonRef | null;
  /** The highest grade the support allows now, why it stops there, and what would lift it. null: cannot be graded yet. */
  cap: Confidence | null; cap_reasons: string[]; to_raise: string[];
  may_raise: boolean;                 // the support now allows more than the grade given. Suggest it, never do it
  lowered_from: Confidence | null; lowered_reason: string | null;
  has_open_contradiction: boolean; contradiction_note: string | null;
  stale: boolean; last_reviewed_at: string;
  observed_at: string | null; valid_from: string | null; valid_to: string | null; classification: Tlp;
  techniques: string[];               // ATT&CK ids, T1566 or T1566.001. CAPABILITY only
  items: ClaimItem[]; hidden_items: number;   // items above this reader's clearance: show the number only
  created_at: string;
}

export interface Relationship {
  id: string; type: string; label: string;                    // label already reads from this profile's side
  direction: "OUT" | "IN" | "BOTH";
  other: { id: string | null; name: string; kind: ProfileKind | null };  // id null: a name nobody has profiled
  role: string; sign: -1 | 0 | 1;
  valid_from: string | null; valid_to: string | null;
  suggested: boolean; explanation: string;                    // found by a machine: draw it dashed, offer accept or remove
  claim: { id: string; confidence: Confidence | null } | null;
}

export interface Note { id: string; body: string; by: PersonRef; at: string }
export interface Task { id: string; profile: ProfileRef; title: string; due: string | null; assignee: PersonRef | null; done_at: string | null }

export interface Gate {
  key: string; label: string; requirement: "required" | "or_reason"; ok: boolean;
  detail: string;                     // what is missing, in words
  tab: ProfileTab; can_override: boolean;
}
export type ProfileTab =
  | "overview" | "branding" | "timeline" | "evidence" | "accounts" | "money" | "groups" | "writing" | "behaviour" | "ideology"
  | "attribution" | "reports" | "history" | "sharing";

export interface Assessment { section: "GROUPS" | "STYLE" | "BEHAVIOUR" | "IDEOLOGY"; assessed: boolean; reason: string; by: PersonRef; at: string }

/** GET /profiles/{id}. Everything the page needs except timeline, network, history, style and compare. */
export interface ProfilePage {
  profile: ProfileCard & {
    summary: string; subject_basis: string; visibility: "TEAM" | "RESTRICTED"; created_at: string; created_by: PersonRef;
    case_reference: string; legal_basis: string; officer_in_case: string;     // the case file's own names, "" when not given
    reopened_reason: string | null;               // set while work_state is REOPENED
    accounts_reviewed_at: string | null; merged_into: ProfileRef | null; merges: Merge[];
    can_write: boolean; can_manage: boolean;      // manage: change owner, visibility and access, merge
  };
  aliases: Alias[]; accounts: Account[]; items: ItemCard[]; claims: Claim[]; relationships: Relationship[]; payments: Payment[]; forums: ForumAccount[];
  notes: Note[]; tasks: Task[]; assessments: Assessment[];
  gates: Gate[];                      // for an actor profile report. The "To complete" bar is the ones with ok=false
  versions: Version[]; reports: ReportRow[]; imports: { id: string; source: ImportSource; created_at: string }[];
  /** null: this reader may not open the section. Show the locked state, not an empty one. */
  behaviour: Indicator[] | null;
  ideology: { motivations: Motivation[] } | null;
  attribution: { hypotheses: Hypothesis[]; identity_locked: boolean };
  sharing: number;                    // firms with something to decide or to send on this profile
}
export interface Merge { id: string; loser: ProfileRef; reason: string; by: PersonRef; at: string; reversed: boolean }

/** GET /profiles/{id}/branding. Ruled-out and deleted pictures are left out. Newest first by `occurred_at`, then `captured_at`. */
export interface Branding { assets: BrandAsset[] }
export interface BrandAsset extends ItemCard {
  width: number | null; height: number | null;      // null while it is being read
  /** Found by comparing pictures. A suggestion, drawn as one. Crops and redrawn copies are not found. */
  looks_like: { item_id: string; title: string; branding: BrandingKind | null; profile: ProfileRef; same_file: boolean }[];
}

export interface TimelineEntry {
  at: string; precision: "time" | "day";
  kind: "EVENT" | "EVIDENCE" | "ACCOUNT" | "RELATIONSHIP" | "CLAIM" | "NOTE" | "PAYMENT" | "FORUM";
  title: string; detail: string; confidence: Confidence | null; suggested: boolean;
  ref: { type: "event" | "item" | "claim" | "relationship" | "account" | "note" | "payment" | "forum_account"; id: string };
}

export interface Network {
  nodes: { id: string; name: string; kind: ProfileKind | null; profiled: boolean; centre: boolean }[];
  /** TIE: a relationship. PAYMENT: what one holder paid the other, all of it. SHARED: both hold the same identifier, always `suggested`. */
  edges: { id: string; kind: "TIE" | "PAYMENT" | "SHARED"; source: string; target: string; label: string; sign: -1 | 0 | 1; suggested: boolean;
           confidence: Confidence | null; from: string | null; to: string | null }[];
  clusters: { ids: string[]; explanation: string }[];         // found by algorithm. Always labelled as a suggestion
}

export interface Compare {
  a: ProfileCard; b: ProfileCard;
  shared_accounts: Account[]; shared_aliases: string[];
  similar_aliases: { a: string; b: string }[];
  shared_sources: { a: ItemCard; b: ItemCard }[]; shared_branding: { a: ItemCard; b: ItemCard; same_file: boolean }[]; shared_groups: { name: string; id: string | null }[];
  style: StyleComparison | null; previous_merge: Merge | null;
}

// ------------------------------------------------------------------ events

export interface EventCard {
  id: string; title: string; kind: EventKind; starts_on: string; ends_on: string | null; precision: "DAY" | "MONTH" | "YEAR";
  summary: string; location: string; classification: Tlp;
  confidence: Confidence | null; items: number;
  starts_time: string | null; ends_time: string | null;      // "14:05", local to utc_offset. Only with precision DAY
  utc_offset: number | null;          // minutes east of UTC. Set whenever a time is
  when: string;                       // the time of day in words, as entered and in UTC. "" when only the day is known
  participants: { profile: ProfileRef | null; name: string; part: string }[];   // part: "attacker", "victim", "witness", ...
  created_by: PersonRef; updated_at: string;
}
export interface EventDetail extends EventCard { evidence: ItemCard[]; rationale: string; reliability: Reliability | null; credibility: Credibility | null; can_write: boolean;
  /** As on a claim: the highest grade the evidence allows now, why it stops there, and what would lift it. */
  cap: Confidence | null; cap_reasons: string[]; to_raise: string[] }

// ------------------------------------------------------------------ group-map import

export type ImportSource = "ROSTER" | "STAFF_LIST" | "CHAT" | "CONTACT_BLOCK" | "STIX";
export interface ImportBatch {
  id: string; profile: ProfileRef; source: ImportSource; state: "REVIEW" | "APPLIED" | "DISCARDED"; item_id: string;
  created_by: PersonRef; created_at: string; notes: string[];
  unread: string[];                   // lines no person was read from. POST /imports/{id}/lines puts one right, or leaves it out
  parties: { id: string; name: string; kind: ProfileKind; identifiers: FoundIdentifier[]; evidence: string;
             match: ProfileRef | null; match_reason: string | null;
             decision: "NEW" | "MATCH" | "NAME_ONLY" | "IGNORE" | null; decided: ProfileRef | null }[];
  ties: { id: string; source_name: string; target_name: string; type: string; label: string; role: string;
          valid_from: string | null; valid_to: string | null; evidence: string; decision: "ACCEPT" | "IGNORE" | null }[];
}

// ------------------------------------------------------------------ analysis

export interface StyleReport {
  fingerprints: { id: string; language: string; words: number; messages: number; sufficiency: "INSUFFICIENT" | "PROVISIONAL" | "SUFFICIENT";
                  habits: { label: string; value: string; example: string | null }[];
                  rhythm: { timed: number; hours_utc: number[]; median_words: number; burst_share: number | null; quiet_hours: string | null } ;
                  created_at: string }[];
  comparisons: StyleComparison[];
  sources: { items: number; words: number };
  calibration: Calibration | null;
}
export interface StyleComparison {
  id: string; other: ProfileRef; language: string; words: number; other_words: number; background: number;
  band: StyleBand; provisional: boolean;
  reasons: { label: string; this_profile: string; other_profile: string; typical: string }[];
  calibration: Calibration | null; saved_item_id: string | null; created_at: string;
}
/** How often the method was wrong when the right answer was known. Always shown beside a result. */
export interface Calibration {
  id: string; language: string; accounts: number; different_pairs: number; same_pairs: number;
  false_match: { CONSISTENT: number; STRONGLY_CONSISTENT: number };      // 0 to 1
  missed_match: { CONSISTENT: number; STRONGLY_CONSISTENT: number };
  synthetic: boolean; created_at: string;
}

export interface Indicator {
  id: string; dimension: string; statement: string; mode: "OBSERVED" | "INFERRED"; counter_evidence: string;
  excerpts: { item_id: string; item_title: string; quote: string; said_at: string }[];   // always three or more
  claim: Claim;
}
export interface Motivation { id: string; value: string; label: string; rank: "PRIMARY" | "SECONDARY" | "PERSONAL"; claim: Claim }
export interface Hypothesis {
  id: string; statement: string; names_person: boolean; status: "OPEN" | "LEADING" | "REJECTED"; reason: string;
  stances: Record<string, "CONSISTENT" | "INCONSISTENT" | "NOT_APPLICABLE">;            // by item id
  inconsistent: number; unanswered: number;       // ranked by fewest inconsistent, not most consistent
}

// ------------------------------------------------------------------ versions and reports

export interface Version {
  id: string; profile: ProfileRef; number: number; purpose: "WORKING" | Purpose;
  state: "IN_REVIEW" | "RETURNED" | "COMPLETE" | "WORKING"; names_person: boolean; author: PersonRef; created_at: string;
  policy_version: string; content_sha256: string; classification: Tlp;
  overrides: { gate: string; label: string; reason: string; by: PersonRef }[];
  reviews: { kind: "INDEPENDENT" | "SELF"; decision: "APPROVED" | "RETURNED"; note: string; by: PersonRef; at: string }[];
  /** What this reader may do. `why` says what stands in the way, e.g. "You can self-review after 14:05 tomorrow." */
  review: { allowed: "INDEPENDENT" | "SELF" | null; why: string };
}
export interface VersionDetail extends Version { claims: Claim[]; gates: Gate[]; sections: string[]; withheld: string[]; can_report: ReportType[];
  cannot_report: { type: ReportType; why: string }[];   // what is missing for a report that the others can be made without
  /** Graded claims in it that nobody but their author has looked at, those that name somebody first. Approving the version does not review
   *  them: POST /claims/{id}/review does. `why` says what stands in the way of this reader. */
  unreviewed: { id: string; label: string; value: string; section: ClaimSection; allowed: boolean; why: string }[] }
export interface ReportRow {
  id: string; profile: ProfileRef; version: number; type: ReportType; sections: string[]; classification: Tlp;
  sha256: string; size: number; filename: string; locked_until: string; superseded_at: string | null; superseded_reason: string | null;
  created_by: PersonRef; created_at: string;
}

/**
 * A report put together by hand, from a frozen version like every other. What a reader needs in order not to be misled is
 * `fixed`: the cover with its label, the review line, the evidence register, the confidence scale and the note that this is a selection.
 */
export type ReportPart =
  | "SUMMARY" | "KEY_JUDGEMENTS" | "IDENTIFIERS" | "BRANDING" | "TIMELINE" | "PAYMENTS" | "GROUPS" | "CAPABILITY" | "STYLE" | "ATTRIBUTION" | "GAPS"   // STANDARD: on
  | "BEHAVIOUR" | "IDEOLOGY" | "IDENTITY" | "REASONING" | "NOTES" | "SOURCES" | "IMAGE_DETAILS" | "REJECTED" | "CUSTODY";           // EXTRA: off
/** GET /versions/{id}/report-options */
export interface ReportOptions {
  /** `available: false` is shown, disabled, with `why`. `needs_reason`: the restricted sections. */
  parts: { key: ReportPart; label: string; group: "STANDARD" | "EXTRA"; on: boolean; available: boolean; why: string; needs_reason: boolean; count: number | null }[];
  fixed: string[];                    // labels of what is always in it
  appendices: AppendixChoice[];       // every accepted item frozen with the version that this reader may open
  classification: Tlp;                // of the version. The report carries the strictest label inside it
  templates: ReportTemplate[];
}
export interface AppendixChoice {
  item_id: string; title: string; kind: ItemKind; state: ItemState; branding: BrandingKind | null; classification: Tlp;
  occurred_at: string | null; captured_at: string; excerpt: string; has_image: boolean; cited: boolean;   // cited: a claim in the version rests on it
  /** Chats only. `incidental`: marked "not a subject" in this chat. `mask`: what the report calls them, such as "Speaker 3", unless the
   *  names are asked for. It is the same in every report from the version, and null for whoever is named. */
  chat: { messages: number; speakers: { key: string; name: string; messages: number; incidental: boolean; mask: string | null }[] } | null;
}
export interface CustomReport {
  title: string;                      // printed on the cover, 3 to 120 characters
  recipient: string; introduction: string;      // may be empty. The introduction is printed as the author's own words
  parts: ReportPart[];
  reason: string | null;              // required when a part `needs_reason`, and when `show_incidental` is set
  appendices: CustomAppendix[];       // in this order: Appendix A, B, C. At most 40
}
export interface CustomAppendix {
  item_id: string; note: string;
  /** For a chat: the messages from one number to another, all when null, and of these speakers, all when null. At most 500 messages. */
  chat: { from_seq: number | null; to_seq: number | null; speakers: string[] | null; show_incidental: boolean } | null;
}
export interface ReportTemplate { id: string; name: string; parts: ReportPart[]; recipient: string; introduction: string; appendix_kinds: (ItemKind | "BRANDING")[]; shared: boolean; mine: boolean }

// ------------------------------------------------------------------ search, home, alerts

/** GET /search?q= for the top bar. At most five of each. */
export interface SearchHits {
  profiles: ProfileCard[];            // both kinds
  events: EventCard[]; items: (ItemCard & { profile: ProfileRef })[];
  identifiers: IdentifierHit[];
  forums: { profile: ProfileRef; forum: string; uid: string; handle: string; seen_at: string }[];       // accounts on forums with that user ID, name or address       // filled when the text holds any
  totals: { actors: number; groups: number; events: number; items: number };
}
/** POST /search/identifiers for pasted text of any length. */
export interface IdentifierHit {
  type: string; type_label: string; value: string; norm: string; strong: boolean; profiles: ProfileRef[]; items: number;
  /** 64 digits that nothing names: one hit for each thing they can be, the likeliest first. Ask which before keeping any. */
  unsure: boolean;
  marked: { held_by: HeldBy; holder: string; belongs_to: string; profile: ProfileRef }[];      // profiles that say it is somebody else's
  payments: { id: string; profile: ProfileRef }[];                                             // for a transaction id
  suggested: SuggestedHolder | null;
}

/** `other`: a second profile to compare with. `item_id`: the evidence it is about. Null for what this reader may not open. */
export interface Alert { id: string; kind: string; message: string; profile: ProfileRef | null; other: ProfileRef | null; item_id: string | null; at: string; read: boolean }

export interface Home {
  tasks: Task[]; reviews: Version[]; reopened: ProfileCard[]; recent: ProfileCard[];
  possibles: { total: number; oldest: ItemCard[] };
  expiring: { total: number; rows: ItemCard[] };              // possibles due for deletion within 14 days
  events: EventCard[]; totals: { actors: number; groups: number; sealed: number; reports: number };
}
/** GET /first-steps. What a new installation still has to do, in order. Administrators get the security steps first. Empty for a viewer. */
export interface FirstSteps {
  hidden: boolean;                    // this person put the list away. PUT /first-steps {hidden}
  steps: { key: string; label: string; detail: string; done: boolean; to: string }[];   // `to`: a page of the portal. "#step-x" is the control marked data-step="x"
}
export interface SavedView { id: string; name: string; kind: ProfileKind; params: Record<string, string>; shared: boolean; mine: boolean }

// ------------------------------------------------------------------ sharing with other firms

/** The labels that may leave for another firm. Null, as every connection starts: nothing may. */
export type MayLeave = "CLEAR" | "GREEN" | "AMBER" | null;
export type PartnerState = "INVITED" | "WAITING" | "ACTIVE" | "PAUSED" | "ENDED";
/** What other firms are told of this installation, and whether it shares. */
export interface PartnerSelf { name: string; sharing: boolean; sharing_at: string | null; sharing_by: string | null; url: string; fingerprint: string }   // url "": nobody can call us, so we join and cannot invite
/** A connection. Administrators only. */
export interface Partner {
  id: string; name: string; their_name: string; state: PartnerState; we_invited: boolean; url: string; most: MayLeave;
  everything: boolean;                    // every profile may be sent to them, later ones too. Otherwise only those in `scope`
  scope: { profile: ProfileRef; members: boolean; count?: number }[];      // as far as this administrator may open them. members: of a group, its members too, also later ones. count: how many it has now
  calls: "WE" | "THEY";                   // who calls whom. Everything goes both ways on one call
  expires_at: string | null; expired: boolean; created_at: string; confirmed_at: string | null; ended_at: string | null; last_ok_at: string | null; last_problem: string;
  fingerprint: string | null;             // of the key their statements are signed with. WAITING: compare it with them, then confirm
  offered_fingerprint: string | null;     // they sign with a new key. Nothing is accepted until somebody has compared and confirmed it
  token_hint: string | null; threads: number;
  mark: string;                           // of what this shows. Sent back with a change, which is refused if somebody changed it since
  follows: string | null;                 // the connection that ended and was the same firm, as an administrator said
}
export interface Partners { self: PartnerSelf; partners: Partner[] }
/** Shown once. The two go to the other firm by two different ways. */
export interface NewConnection { partner: Partner; invitation: string; secret: string }

export type ShareType = "alias" | "id" | "forum" | "status" | "summary" | "role" | "language" | "claim" | "event" | "tie" | "picture";
/** One thing said about a subject. `words` is the line to show. `group`: entries with the same one answer the same question. */
export interface ShareEntry {
  key: string; type: ShareType; group: string; label: Tlp; words: string; origin: string[];       // who it began with: "us", or a firm by its name
  more?: { name: string; text: string }[];       // every word of it that `words` leaves out
  value?: string; kind?: string; section?: ClaimSection; about?: string; confidence?: Confidence | null; sources?: number; title?: string; sha256?: string; branding?: BrandingKind;
}
export interface ShareVerdict { value: "ADEQUATE" | "NOT_ADEQUATE"; reason: string }
/** What one firm has on one row. */
export interface ShareCell {
  thread_id: string; entry: ShareEntry | null; picture: { shown: boolean; note: string } | null;   // picture: GET /sharing/{thread}/pictures/{sha256} once shown
  same: boolean; from_us: boolean;
  decision: { decision: "TAKEN" | "DENIED"; reason: string; by: PersonRef; at: string; changed: boolean } | null;      // ours, on theirs. changed: they say something else since
  offered: boolean; sent: boolean; stays: string | null;              // of our own entry: goes with the next release, was in the last one, why it cannot go
  answer: { decision: "TAKEN" | "DENIED"; reason: string } | null;    // theirs, on ours
  kept: { reason: string; by: PersonRef; at: string } | null;         // we keep ours against that
  they_keep: string | null;                                           // they keep theirs against our denial, with the reason or ""
  to_do: "DECIDE" | "ANSWER" | null;
}
export interface ShareRow { key: string; type: ShareType; group: string; ours: ShareEntry | null; cells: ShareCell[] }       // one cell for each thread, in their order
export interface ShareSaid {
  number: number; at: string | null; written: string; label: Tlp; verdict: ShareVerdict | null; note: string; withdrawn: string | null; closed: string | null;
  entries: number; unread: number; by: PersonRef | null; kept_whole: string | null;       // kept_whole: they keep their profile although we call it not adequate
}
export type ShareStatus = "DRAFT" | "SENDING" | "UP_TO_DATE" | "TO_PLACE" | "TO_DECIDE" | "WITHDRAWN" | "WITHDRAWN_BY_US" | "CLOSED";
/** One subject between us and one partner. */
export interface ShareThread {
  id: string; title: string; kind: ProfileKind; classification: Tlp; started_by_us: boolean; status: ShareStatus; attention: number; created_at: string; updated_at: string;
  closed_at: string | null; closed_reason: string; profile: ProfileRef | null; delivered: boolean; theirs: ShareSaid | null; ours: ShareSaid | null;
  unsent: boolean;                        // somebody here decided or changed something that they have not been sent
  partner: { id: string; name: string; state: PartnerState; most: MayLeave; problem: string; covers: boolean | null };      // covers: this profile was chosen for them. Null while it is with none of ours
  similar: ProfileCard[];                 // until it is put to one of ours: profiles this reader may open that look like it, each with `match`
}
export interface ShareDraft {
  offered: string[]; verdict: ShareVerdict["value"] | null; verdict_reason: string; note: string; withdrawn: boolean; label: Tlp; entries: number; mark: string;
  held: { key: string; what: string; why: string }[]; changed: boolean;       // changed: what Send would say is not what they have
  why_not: string | null;                 // why nothing can be sent now
  hidden?: number;                        // offered entries this reader cannot open, or that are gone. Their keys would name them
}
export interface ShareList extends Page<ShareThread> { allowed: boolean; partners: { id: string; name: string; state: "ACTIVE" | "PAUSED"; most: MayLeave; covers: boolean }[] }      // nothing can be prepared for a paused one. covers: the profile this was asked for was chosen for them
/** All firms side by side on one subject. */
export interface SharePage {
  profile: ProfileRef | null; can_write: boolean; allowed: boolean; partners: ShareList["partners"]; rows: ShareRow[];
  threads: (ShareThread & { draft: ShareDraft; verdict_to_answer: boolean; verdict_kept: { reason: string; by: PersonRef; at: string } | null })[];
}
export interface ShareTaken { taken: string[]; refused: { key: string; what: string; why: string }[] }
/** Word for word what would leave. Send `mark` back to release exactly this. */
export interface SharePreview {
  partner: string; title: string; label: Tlp; mark: string; why_not: string | null; held: ShareDraft["held"];
  entries: { type: ShareType; new: boolean; words: string; more?: { name: string; text: string }[]; label: Tlp; confidence: Confidence | null; sources: number | null }[];      // new: they do not have it yet, or have other words
  dropped: string[];                      // they have it from us, and after this send they are told that we share it no more
  hidden?: number;
  answers: { decision: "TAKEN" | "DENIED"; reason: string; words: string }[]; kept: { reason: string; words: string }[];
  verdict: ShareVerdict | null; note: string; withdrawn: string | null; closed: string | null;
}

// ------------------------------------------------------------------ administration

export interface UserRow {
  id: string; name: string; email: string; role: Role; clearance: Tlp; sections: RestrictedSection[]; is_active: boolean; last_sign_in: string | null; created_at: string;
  is_master: boolean;
  last_address: string | null;        // where the last sign-in came from
  failed_day: number;                 // wrong sign-ins in the last 24 hours
  locked_until: string | null;        // sign-in is locked until then, for somebody at least; POST /users/{id}/unlock ends it
}
/** Shown once, straight after an account is created or reset. It cannot be fetched again. */
export interface NewCredentials { id: string; password: string; otpauth: string; qr_svg: string; recovery_codes: string[] }

/** One row of the ledger, as far as this reader may know it. A master administrator gets every field of every row from GET /ledger. */
export interface LedgerRow {
  seq: number; at: string; actor: string; action: string; label: string; object_type: string | null; object_id: string | null; profile: ProfileRef | null; detail: Record<string, unknown>;
  actor_id: string | null;            // null for the product itself, the command line and somebody not signed in
  actor_email: string | null;         // for administrators and reviewers
  object: { type: string | null; id: string | null; label: string | null } | null;   // the label only where the reader may open it
  address: string | null;             // where the request came from, for administrators and reviewers
  session: string | null;             // the sign-in session that wrote it, for administrators and reviewers
}
/** `unanchored` rows lie after the newest copy in locked storage: cut or rewritten, they would pass the check. */
export interface LedgerVerdict { rows: number; anchors: number; intact: boolean; problems: string[]; checked_at: string; unanchored: number; unanchored_since: string | null; restored: string[]; /** That the server's clock was set back, in words, or "". */ clock: string }
/** GET /ledger/state. `intact` is what the last check said, null when there was none. */
export interface LedgerState { rows: number; unanchored: number; unanchored_since: string | null; anchor: number | null; anchored_at: string | null; checked_at: string | null; intact: boolean | null }
/** A ledger export that was made. The file is not kept: compare the one somebody holds by its SHA-256. */
export interface LedgerExport {
  id: string; by: { id: string | null; name: string }; at: string; filters: Record<string, unknown>;
  first_seq: number | null; last_seq: number | null; rows: number;
  complete: boolean;                  // an unbroken run of rows, which alone shows that none is missing
  filename: string; sha256: string; size: number; fingerprint: string;
}
export interface SigningKey { fingerprint: string; created_at: string; retired_at: string | null }
/** A profile whose owner's account is switched off. For a master administrator. */
export interface OwnerlessProfile { id: string; kind: ProfileKind; display_name: string; classification: Tlp; visibility: "TEAM" | "RESTRICTED"; owner_id: string; owner_name: string; listed: number }

export interface Settings {
  policy: { version: string; activated_at: string; text: string };
  declarations: { key: "PROHIBITED_CONTENT_POLICY" | "RESPONSIBLE_PERSON" | "LAWFUL_BASIS"; label: string; help: string; value: string | null; by: PersonRef | null; at: string | null }[];
  health: { key: string; label: string; ok: boolean; detail: string }[];
  calibrations: Calibration[];
  signing_keys: SigningKey[];         // the key that signs packs and ledger exports first, then the retired ones
  sessions: { id: string; created_at: string; last_seen_at: string; current: boolean; address: string | null }[];     // this user's own
}
