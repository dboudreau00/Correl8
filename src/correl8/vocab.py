"""The words for every code in the contract, in one place, so no screen or report invents its own."""
from __future__ import annotations

from noctornal_ontology import EDGE_TYPES

LABELS: dict[str, dict[str, str]] = {
    "tlp": {"CLEAR": "TLP:CLEAR", "GREEN": "TLP:GREEN", "AMBER": "TLP:AMBER", "AMBER_STRICT": "TLP:AMBER+STRICT", "RED": "TLP:RED"},
    "confidence": {"LOW": "Low", "MODERATE": "Moderate", "HIGH": "High"},
    "reliability": {"A": "Completely reliable", "B": "Usually reliable", "C": "Fairly reliable", "D": "Not usually reliable",
                    "E": "Unreliable", "F": "Cannot be judged"},
    "credibility": {"1": "Confirmed by other sources", "2": "Probably true", "3": "Possibly true", "4": "Doubtful", "5": "Improbable",
                    "6": "Cannot be judged"},
    "role": {"VIEWER": "Viewer", "ANALYST": "Analyst", "REVIEWER": "Reviewer", "ADMIN": "Administrator"},
    "restricted_section": {"BEHAVIOUR": "Behaviour", "IDEOLOGY": "Ideology", "IDENTITY": "Identity"},
    "profile_kind": {"INDIVIDUAL": "Actor", "GROUP": "Group"},
    "status": {"ACTIVE": "Active", "DORMANT": "Dormant", "ARRESTED": "Arrested", "RETIRED": "Retired", "UNKNOWN": "Unknown"},
    "work_state": {"DRAFT": "Draft", "WORKING": "Working", "IN_REVIEW": "In review", "COMPLETE": "Complete", "REOPENED": "Reopened"},
    "visibility": {"TEAM": "Everyone with clearance", "RESTRICTED": "Only people who were given access"},
    "item_kind": {"IMAGE": "Image", "LINK": "Link", "CHAT": "Chat", "DUMP": "Dump", "DUMP_MATCH": "Dump match", "FILE": "File",
                  "TEXT": "Text", "ANALYSIS": "Analysis"},
    "branding": {"AVATAR": "Avatar", "LOGO": "Logo", "BANNER": "Banner", "THREAD": "Thread design", "ADVERT": "Advertisement", "SITE": "Site",
                 "OTHER": "Other"},
    "item_state": {"POSSIBLE": "Possible", "LINKED": "Linked", "SEALED": "Sealed", "RULED_OUT": "Ruled out"},
    "provenance_class": {"PARTY": "We took part in it", "OPEN_GROUP": "Open group or channel", "SEIZED": "Seized", "DISCLOSED": "Disclosed to us",
                         "LEAKED": "Leaked", "THIRD_PARTY": "From a third party", "UNKNOWN": "Not known"},
    "acquisition": {"MANUAL_UPLOAD": "Uploaded", "PASTED": "Pasted", "LINK_CAPTURE": "Captured from a link", "EXTRACTED": "Taken from a dump",
                    "GENERATED": "Made by Correl8"},
    "claim_section": {"OVERVIEW": "Overview", "ACTIVITY": "Activity", "CAPABILITY": "Capability", "GROUPS": "Groups", "STYLE": "Typing signature",
                      "BEHAVIOUR": "Behaviour", "IDEOLOGY": "Ideology and motivation", "ATTRIBUTION": "Attribution", "IDENTITY": "Real identity"},
    "stance": {"STATED": "Stated", "OBSERVED": "Observed", "INFERRED": "Inferred"},
    "basis": {"DIRECT_OBSERVATION": "Seen directly", "THIRD_PARTY_REPORT": "Reported by someone else", "ANALYST_INFERENCE": "Worked out by an analyst",
              "SELF_CLAIM": "The actor's own statement about themselves", "LEGAL_PROCESS": "Obtained through legal process"},
    "control": {"CLAIMED": "They say it is theirs", "OBSERVED": "Seen in use", "CONFIRMED": "Confirmed"},
    "held_by": {"ACTOR": "Their own", "EXCHANGE": "An exchange's", "MIXER": "A mixer's", "PAYMENT_SERVICE": "A payment service's",
                "PERSON": "Another person's", "OTHER": "Somebody else's"},
    "forum_status": {"ACTIVE": "Active", "BANNED": "Banned", "DELETED": "Shown as deleted", "GONE": "Page not there", "UNKNOWN": "Not said"},
    "forum_basis": {"SIGNED_KEY": "A message signed with the same key", "WALLET": "Control of a wallet that is theirs",
                    "CONTACT": "Contact through an account outside the forum", "PROVIDER": "Records from a provider", "SEIZED": "A seized device or server",
                    "CAPTURES": "Independent captures that agree", "JOINED": "The same join date", "POSTS": "The same posts or links",
                    "KEY_SHOWN": "The same key shown on the page", "STYLE": "The same way of writing", "STAFF": "Staff said so"},
    "link_result": {"THERE": "Still there", "CHANGED": "Changed", "GONE": "Gone", "ANSWERS": "The address answers", "NO_ANSWER": "The address does not answer"},
    "event_kind": {"ATTACK": "Attack", "LEAK": "Leak", "SALE": "Sale", "DISPUTE": "Dispute", "BAN": "Ban", "ARREST": "Arrest", "TAKEDOWN": "Takedown",
                   "REBRAND": "Rebrand", "SPLIT": "Split", "RECRUITMENT": "Recruitment", "MEETING": "Meeting", "OTHER": "Other"},
    "precision": {"DAY": "Day", "MONTH": "Month", "YEAR": "Year"},
    "purpose": {"WORKING": "Working export", "ACTOR": "Actor profile", "ATTRIBUTION": "Attribution report", "STIX": "STIX export"},
    "version_state": {"WORKING": "Working", "IN_REVIEW": "In review", "RETURNED": "Returned", "COMPLETE": "Complete"},
    "report_type": {"WORKING": "Working export", "ONE_PAGE": "One-page summary", "ACTOR": "Actor profile", "ATTRIBUTION": "Attribution report",
                    "STIX": "STIX 2.1 bundle", "EVIDENCE_PACK": "Evidence pack", "CUSTOM": "Custom report"},
    "report_part": {"SUMMARY": "Summary", "KEY_JUDGEMENTS": "Key judgements", "IDENTIFIERS": "Handles, accounts and identifiers", "BRANDING": "Branding",
                    "TIMELINE": "Activity timeline", "PAYMENTS": "Payments", "GROUPS": "Groups and associates", "CAPABILITY": "Capability and methods",
                    "STYLE": "Typing signature", "ATTRIBUTION": "Attribution", "GAPS": "What is not known", "BEHAVIOUR": "Behaviour",
                    "IDEOLOGY": "Ideology and motivation", "IDENTITY": "Real identity", "REASONING": "Reasoning behind each claim",
                    "NOTES": "Analyst notes", "SOURCES": "Where the evidence came from", "IMAGE_DETAILS": "Picture details",
                    "REJECTED": "Considered and rejected", "CUSTODY": "Custody log"},
    "style_band": {"INSUFFICIENT_TEXT": "Not enough text", "NO_BACKGROUND": "Not enough other writers to compare with", "INCONSISTENT": "Inconsistent",
                   "INCONCLUSIVE": "Inconclusive", "CONSISTENT": "Consistent", "STRONGLY_CONSISTENT": "Strongly consistent"},
    "sufficiency": {"INSUFFICIENT": "Not enough text", "PROVISIONAL": "Provisional", "SUFFICIENT": "Enough text"},
    "indicator_mode": {"OBSERVED": "Observed", "INFERRED": "Inferred"},
    "motivation_rank": {"PRIMARY": "Primary", "SECONDARY": "Secondary", "PERSONAL": "Personal"},
    "hypothesis_status": {"OPEN": "Open", "LEADING": "Leading", "REJECTED": "Rejected"},
    "hypothesis_stance": {"CONSISTENT": "Consistent", "INCONSISTENT": "Inconsistent", "NOT_APPLICABLE": "Not applicable"},
    "import_source": {"ROSTER": "Roster", "STAFF_LIST": "Staff list", "CHAT": "Chat", "CONTACT_BLOCK": "Contact block", "STIX": "STIX bundle"},
    "import_decision": {"NEW": "New profile", "MATCH": "Match", "NAME_ONLY": "Name only", "ACCEPT": "Accept", "IGNORE": "Ignore"},
    "gate": {"subject_basis": "Why this is a subject", "classification": "Classification and owner", "primary_identifier": "A handle and an identifier",
             "claims_graded": "Claims graded", "sealed_exhibit": "Sealed evidence", "accounts_reviewed": "Accounts reviewed", "groups": "Groups",
             "typing_signature": "Typing signature", "behaviour": "Behaviour", "ideology": "Ideology and motivation",
             "hypotheses": "Two or more hypotheses", "contradictions": "Contradictions dealt with", "exhibits_verified": "Evidence files match their hashes",
             "reviewed": "Second reviewer"},
    "declaration": {"PROHIBITED_CONTENT_POLICY": "Prohibited content policy", "RESPONSIBLE_PERSON": "Person responsible",
                    "LAWFUL_BASIS": "Lawful basis"},
}

#: The names the portal reads these groups by, beside the longer ones above.
LABELS |= {short: LABELS[name] for short, name in {
    "kind": "item_kind", "state": "item_state", "classification": "tlp", "section": "claim_section", "event": "event_kind", "band": "style_band",
    "source": "import_source", "provenance": "provenance_class", "rank": "motivation_rank", "judgement": "hypothesis_stance",
    "report": "report_type"}.items()}
LABELS["timeline"] = {"EVENT": "Event", "EVIDENCE": "Evidence", "ACCOUNT": "Account", "RELATIONSHIP": "Relationship", "CLAIM": "Claim", "NOTE": "Note",
                      "PAYMENT": "Payment", "FORUM": "Forum"}

_PEOPLE, _KINDS = {"IDENTITY", "PERSON"}, {"INDIVIDUAL", "GROUP"}


def _kinds(nodes) -> list[str]:
    return [k for k, hit in (("INDIVIDUAL", _PEOPLE & set(nodes)), ("GROUP", "GROUP" in nodes)) if hit]


#: NocTORnal's ties between actors, those that make sense between two profiles. `from` and `to` are profile kinds.
RELATIONSHIPS: dict[str, dict] = {
    e.key: {"key": e.key, "label": e.display_name, "inverse": e.inverse_name, "sign": e.default_sign, "directed": e.is_directed,
            "from": _kinds(e.src_node_types), "to": _kinds(e.dst_node_types)}
    for e in EDGE_TYPES
    if _kinds(e.src_node_types) and _kinds(e.dst_node_types) and e.key not in ("SAME_AS", "ALIAS_OF", "ATTRIBUTED_TO")}

DIMENSIONS = {
    "MOTIVATION": ("Motivation", "Money, status, revenge, belief, thrill"),
    "RISK": ("Risk and operational security", "Reuses identifiers, changes accounts after exposure, discusses arrests"),
    "CONFLICT": ("Conflict", "Response to scam accusations, disputes and bans"),
    "TRUST": ("Trust", "Who they vouch for, use of escrow, willingness to deal directly"),
    "STATUS": ("Status and ego", "Boasting, credit seeking, reaction to criticism"),
    "INFLUENCE": ("Influence tactics", "Urgency, flattery, threats, impersonation"),
    "TEMPO": ("Tempo", "Planning horizon, consistency, active periods")}

MOTIVATIONS = {"accidental": "Accidental", "coercion": "Coercion", "dominance": "Dominance", "ideology": "Ideology", "notoriety": "Notoriety",
               "organizational-gain": "Organizational gain", "personal-gain": "Personal gain", "personal-satisfaction": "Personal satisfaction",
               "revenge": "Revenge", "unpredictable": "Unpredictable"}

#: Ledger actions in words. One that is missing is shown as its own name in lower case.
ACTIONS: dict[str, str] = {
    # people and sign-in
    "SIGNED_IN": "Signed in", "SIGNED_OUT": "Signed out", "SIGN_IN_FAILED": "Sign-in failed", "CONFIRM_FAILED": "Wrong confirmation code",
    "CONFIRMED_AGAIN": "Entered a fresh code", "PASSWORD_CHANGED": "Password changed", "RECOVERY_CODES_ISSUED": "New recovery codes",
    "SESSION_ENDED": "Session ended", "ACCOUNT_CREATED": "Account created", "ACCOUNT_CHANGED": "Account changed",
    "ACCOUNT_RESET": "Sign-in details reset", "MASTER_GRANTED": "Made a master administrator", "MASTER_REMOVED": "No longer a master administrator",
    "ACCESS_REFUSED": "Request refused", "USERS_LISTED": "Account list read",
    # the deployment
    "POLICY_LOADED": "Rules file loaded", "DECLARATION_MADE": "Declaration recorded", "LEDGER_VERIFIED": "Ledger checked",
    "BACKUP_MADE": "Backup made", "BACKUP_FAILED": "Backup failed", "BACKUP_VERIFIED": "Backup checked", "BACKUPS_REMOVED": "Old backups removed",
    "BACKUP_SETTINGS": "Backup schedule set", "LEDGER_RESTORED": "Restored from a backup", "FILE_RESTORED": "File put back from a backup",
    "LEDGER_READ": "Activity log read", "LEDGER_EXPORTED": "Activity log exported", "LEDGER_ANCHORED": "Ledger anchored by hand",
    "SIGNING_KEY_MADE": "Signing key made",
    # profiles
    "HOME_OPENED": "Home page opened", "FIRST_STEPS_HIDDEN": "First steps put away", "FIRST_STEPS_SHOWN": "First steps brought back",
    "PROFILE_CREATED": "Profile created", "PROFILE_OPENED": "Profile opened",
    "PROFILE_CHANGED": "Profile changed", "ACCESS_CHANGED": "Access changed", "PROFILE_MERGED": "Profiles merged",
    "MERGE_UNDONE": "Merge undone", "PROFILE_SPLIT": "Profile split", "PROFILE_REOPENED": "Profile reopened",
    "PROFILE_EXPORTED": "Table exported", "PROFILES_EXPORTED": "Profile list exported", "PROFILES_COMPARED": "Profiles compared",
    "ALIAS_ADDED": "Alias added", "ALIAS_REMOVED": "Alias removed", "ACCOUNTS_REVIEWED": "Accounts reviewed",
    "NOTE_ADDED": "Note added", "NOTE_REMOVED": "Note removed", "TASK_ADDED": "Task added", "TASK_CHANGED": "Task changed",
    "VIEW_SAVED": "View saved", "VIEW_REMOVED": "View removed",
    "IDENTIFIERS_SEARCHED": "Identifiers looked up", "EVIDENCE_SEARCHED": "Evidence searched",
    "PROFILES_LISTED": "Profile list read", "EVENTS_LISTED": "Event list read", "REPORTS_LISTED": "Report list read",
    "SEARCHED": "Searched", "OWNER_TAKEN": "Profile given to a new owner",
    # accounts on a profile. ACCOUNT_CHANGED, above, is recorded for these and for sign-in accounts alike
    "ACCOUNT_ADDED": "Account added to a profile", "ACCOUNT_REMOVED": "Account removed from a profile",
    "PAYMENT_ADDED": "Payment recorded", "PAYMENT_CHANGED": "Payment changed", "PAYMENT_REMOVED": "Payment removed",
    "FORUM_ACCOUNT_ADDED": "Forum account added", "FORUM_ACCOUNT_MOVED": "Forum account moved with its evidence", "FORUM_SEEN": "Forum sighting recorded",
    "FORUM_TAKEN_BACK": "Forum sighting taken back", "FORUM_UNSUPPORTED": "Forum sighting lost its evidence", "FORUM_LINKED": "Said why a changed forum account is the same",
    "FORUM_UNLINKED": "Took back why a forum account is the same", "FORUM_REMARKED": "Remark on a forum's staff", "FORUM_UNREMARKED": "Remark on a forum taken back",
    "LINK_CHECKED": "Link checked again", "LINK_ASKED": "Asked whether a link still answers",
    # evidence
    "ITEM_ADDED": "Item added", "ITEM_READ": "Item read by the file reader", "ITEM_READ_FAILED": "Item could not be read",
    "ITEM_OPENED": "Item opened", "ITEM_IMAGE_SHOWN": "Picture shown", "ITEM_DOWNLOADED": "Original downloaded",
    "ITEM_CHANGED": "Item changed", "ITEM_MOVED": "Item moved to another profile", "ITEM_LINKED": "Item accepted", "ITEM_RULED_OUT": "Item ruled out",
    "ITEM_RETURNED_TO_POSSIBLE": "Item put back as possible", "ITEM_SEALED": "Item sealed", "SEAL_LENGTHENED": "Lock lengthened",
    "ITEM_RETENTION_SET": "Kept longer", "ITEM_PURGED": "Item purged, its file destroyed", "DUMP_ORIGINAL_DELETED": "Dump original deleted",
    "ITEM_DELETE_REFUSED": "Deletion refused", "ITEM_TRASHED": "Item deleted, in the trash", "ITEM_RESTORED": "Item restored from the trash", "ITEM_FILE_RESTORED": "File put back from a copy",
    "EVIDENCE_VERIFY_ASKED": "Check of every file asked for", "EVIDENCE_VERIFIED_ALL": "Every stored file checked",
    "CUSTODY_EXPORTED": "Custody record exported", "DISCLOSURE_SCHEDULE_EXPORTED": "Disclosure schedule exported",
    "DUMP_SEARCHED_AGAIN": "Dump searched again", "ITEM_SOURCE_SET": "Source grouping changed", "ITEM_VERIFIED": "File checked",
    "ITEM_INTEGRITY_FAILED": "File did not match its hash", "CHAT_READ": "Chat read", "CHAT_SPEAKER_SET": "Speaker identified",
    "LINK_CAPTURED": "Link captured", "LINK_CAPTURE_REFUSED": "Link not captured",
    # claims, events and relationships
    "CLAIM_ADDED": "Claim added", "CLAIM_CHANGED": "Claim changed", "CLAIM_ITEM_ADDED": "Evidence linked to a claim",
    "CLAIM_ITEM_REMOVED": "Evidence removed from a claim", "CLAIM_GRADED": "Claim graded", "REPORT_SUPERSEDED": "Report superseded", "ITEM_READ_AGAIN": "Item read again", "ACCOUNT_UNLOCKED": "Account unlocked",
    "FILE_KEY_ROTATED": "File key rotated", "KEYS_ROTATED": "Keys rotated", "CLAIM_LOWERED": "Grade lowered",
    "CLAIM_REVIEWED": "Claim reviewed", "CLAIM_CONFIRMED_CURRENT": "Claim confirmed current", "CLAIM_WITHDRAWN": "Claim withdrawn",
    "EVENT_ADDED": "Event added", "EVENT_OPENED": "Event opened", "EVENT_CHANGED": "Event changed", "EVENT_GRADED": "Event graded",
    "EVENT_UNGRADED": "Event grade removed", "EVENT_REMOVED": "Event removed", "EVENT_LEFT_PROFILE": "Profile taken off an event",
    "RELATIONSHIP_ADDED": "Relationship added", "RELATIONSHIP_SUGGESTED": "Relationship suggested",
    "RELATIONSHIP_ACCEPTED": "Suggestion accepted", "RELATIONSHIP_CHANGED": "Relationship changed",
    "RELATIONSHIP_REMOVED": "Relationship removed", "NETWORK_VIEWED": "Network viewed", "IMPORT_STARTED": "Group map import started",
    "IMPORT_VIEWED": "Group map import opened", "IMPORT_DECIDED": "Group map reviewed", "IMPORT_LINE_SETTLED": "Line of a group map corrected", "IMPORT_APPLIED": "Group map applied",
    "IMPORT_DISCARDED": "Group map discarded",
    # analysis
    "STYLE_VIEWED": "Typing signature opened", "STYLE_FINGERPRINTED": "Typing signature run", "STYLE_COMPARED": "Writing compared",
    "STYLE_SAVED": "Writing comparison saved", "STYLE_CALIBRATED": "Typing method calibrated", "SECTION_ASSESSED": "Section assessed",
    "INDICATOR_ADDED": "Behaviour indicator added", "INDICATOR_REMOVED": "Behaviour indicator removed",
    "MOTIVATION_ADDED": "Motivation added", "MOTIVATION_REMOVED": "Motivation removed", "HYPOTHESIS_ADDED": "Hypothesis added",
    "HYPOTHESIS_CHANGED": "Hypothesis changed", "HYPOTHESIS_REMOVED": "Hypothesis removed",
    "HYPOTHESIS_WEIGHED": "Evidence weighed against a hypothesis",
    # other firms. A row with a partner's name for an actor was written by what their Correl8 sent
    "SHARING_ALLOWED": "Sharing with other firms allowed", "SHARING_STOPPED": "Sharing with other firms stopped", "INSTALLATION_NAMED": "Name for other firms set",
    "PARTNERS_LISTED": "Connections read", "PARTNER_INVITED": "Firm invited", "PARTNER_JOINED": "Firm joined", "PARTNER_CONFIRMED": "Connection confirmed", "PARTNER_SAME_FIRM": "Joined to an ended connection",
    "PARTNER_CHANGED": "Connection changed", "PARTNER_SCOPE": "Profiles chosen for a firm", "PARTNER_PAUSED": "Connection paused", "PARTNER_RESUMED": "Connection resumed",
    "PARTNER_RENEWED": "New token and secret made", "PARTNER_ENDED": "Connection ended", "PARTNER_KEY_OFFERED": "Firm signs with a new key",
    "SHARES_LISTED": "Shared profiles listed", "SHARE_DRAFTED": "Share prepared", "SHARE_CHANGED": "Share changed", "SHARE_RELEASED": "Sent to another firm",
    "SHARE_DELIVERED": "Received by the other firm", "SHARE_NUMBER_MOVED": "Numbering moved on after a restore", "SHARE_RECEIVED": "Received from another firm", "SHARE_OPENED": "Shared profile opened",
    "SHARE_PLACED": "Shared profile put to one of ours", "SHARE_TAKEN": "Entries added from another firm", "SHARE_DENIED": "Entries of another firm denied",
    "SHARE_KEPT": "Ours kept against an objection", "SHARE_UNDECIDED": "Decision taken back", "SHARE_WITHDRAWN": "Share withdrawn",
    "SHARE_CLOSED": "Share closed", "SHARE_REOPENED": "Share opened again",
    # versions and reports
    "WORKING_VERSION_MADE": "Working version made", "REPORT_PLANNED": "Report choices opened", "TEMPLATE_SAVED": "Report template saved",
    "TEMPLATE_REMOVED": "Report template removed", "VERSION_SUBMITTED": "Version submitted", "VERSION_OPENED": "Version opened", "VERSION_APPROVED": "Version approved",
    "VERSION_RETURNED": "Version returned", "REPORT_MADE": "Report made", "REPORT_DOWNLOADED": "Report downloaded",
    "REPORT_VERIFIED": "Report file checked", "REPORT_DAMAGED": "Report did not match its hash"}
