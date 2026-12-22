// Generated from docs/schemas/*.schema.json. Run: node scripts/generate-types.mjs
export type ActorRole = "owner" | "counterparty";

export type AgreementKind = "pass" | "loan";

export type AgreementRef = {
  "kind": AgreementKind;
  "ref_id": string;
  "owner_id": string;
};

export type ArtifactKind = "loan_doc" | "amendment" | "reminder" | "reply";

export type Business = {
  "business_id": string;
  "name": string;
  "branch"?: string | null;
  "biz_reg_no"?: string | null;
};

export type Case = {
  "case_id": string;
  "pass_id": string;
  "notice_id": string;
  "decision": Decision;
  "reasons": (ReasonCode)[];
  "summary": string;
  "classification"?: NoticeClassification | null;
  "money"?: MoneySummary | null;
  "routes"?: (Route)[];
  "excluded_routes"?: (ExcludedRoute)[];
  "checklist"?: (string)[];
  "draft_ids"?: (string)[];
  "supersedes_case_id"?: string | null;
  "latest_case_id"?: string | null;
  "created_at": string;
};

export type Citation = {
  "citation_id": string;
  "source_id": string;
  "article": string;
  "quote": string;
  "source_version"?: string | null;
};

export type ConfirmationState = "none" | "owner_confirmed" | "counterparty_confirmed" | "both_confirmed" | "change_requested" | "declined";

export type ConfirmChoice = "confirm" | "request_change" | "decline";

export type ConfirmTargetKind = "document" | "repayment";

export type Contract = {
  "product_name": string;
  "total_sessions": number | null;
  "price": number | null;
  "signed_on": string;
  "expires_on"?: string | null;
  "prepayment_guarantee"?: GuaranteeStatus;
  "clauses"?: (ContractClause)[];
  "version"?: number;
};

export type ContractClause = {
  "clause_id": string;
  "title": string;
  "text": string;
};

export type CounterpartyResponse = {
  "response_id": string;
  "outbox_id": string;
  "choice": ResponseChoice;
  "proposed_due_on"?: string | null;
  "at": string;
};

export type Decision = "ACTION" | "SILENT" | "HOLD";

export type Draft = {
  "draft_id": string;
  "case_id": string;
  "route": Route;
  "title": string;
  "body": string;
  "citations"?: (Citation)[];
  "evidence"?: (EvidenceItem)[];
  "missing_info"?: (string)[];
  "status"?: DraftStatus;
  "origin"?: DraftOrigin;
  "supersedes_draft_id"?: string | null;
  "snapshot": VersionSnapshot;
  "created_at": string;
};

export type DraftOrigin = "writer" | "user_edit";

export type DraftStatus = "pending_approval" | "approved" | "mock_sent" | "rejected" | "invalidated" | "superseded";

export type EventEnvelope = {
  "event_id": string;
  "owner_id": string;
  "ref": AgreementRef;
  "kind": EventKind;
  "source_kind": SourceKind;
  "source_ref": string;
  "payload_hash": string;
  "occurred_at": string;
  "received_at": string;
  "as_of": string;
  "sequence": number;
  "replay_id"?: string | null;
};

export type EventKind = "notice" | "loan_message" | "loan_response" | "deadline" | "repayment";

export type EvidenceItem = {
  "label": string;
  "source_ref"?: string | null;
};

export type ExcludedRoute = {
  "route": Route;
  "reason": string;
};

export type FundedStatus = "unknown" | "confirmed";

export type Goal = "continue_using" | "want_to_end" | "deadline_matters" | "flexible";

export type GuaranteeStatus = "unknown" | "not_stated" | "stated" | "verified";

export type Installment = {
  "months": number;
  "paid_count": number;
  "next_billing_on"?: string | null;
};

export type InterestKind = "none_explicit" | "agreed" | "unknown";

export type InterestTerms = {
  "kind"?: InterestKind;
  "annual_rate_pct"?: number | null;
  "basis_ref"?: string | null;
};

export type LoanAgreement = {
  "loan_id": string;
  "owner_id": string;
  "role": LoanRole;
  "counterparty_ref": string;
  "principal"?: number | null;
  "due_on"?: string | null;
  "interest"?: InterestTerms;
  "funded_status"?: FundedStatus;
  "terms_version": number;
  "repayment_version"?: number;
  "status"?: LoanStatus;
  "repayments"?: (Repayment)[];
  "source_refs"?: (string)[];
};

export type LoanArtifact = {
  "artifact_id": string;
  "case_id": string;
  "loan_id": string;
  "kind": ArtifactKind;
  "title": string;
  "body": string;
  "version": number;
  "citations"?: (Citation)[];
  "evidence"?: (EvidenceItem)[];
  "snapshot": LoanSnapshot;
  "status"?: DraftStatus;
  "confirmation"?: ConfirmationState | null;
  "supersedes_artifact_id"?: string | null;
  "created_at": string;
};

export type LoanCase = {
  "case_id": string;
  "event_id": string;
  "loan_id": string;
  "decision": Decision;
  "reasons": (LoanReasonCode)[];
  "summary": string;
  "checklist"?: (string)[];
  "artifact_ids"?: (string)[];
  "supersedes_case_id"?: string | null;
  "created_at": string;
};

export type LoanConfirmation = {
  "confirmation_id": string;
  "loan_id": string;
  "target_kind": ConfirmTargetKind;
  "target_id": string;
  "target_version": number;
  "target_hash": string;
  "actor_role": ActorRole;
  "choice": ConfirmChoice;
  "confirmed_at": string;
};

export type LoanOutboxItem = {
  "outbox_id": string;
  "artifact_id": string;
  "recipient_ref": string;
  "saved_at": string;
};

export type LoanReasonCode = "duplicate_event" | "semantic_duplicate" | "already_completed" | "not_deadline_yet" | "reminder_off" | "declined_this_cycle" | "already_responded" | "newer_event_exists" | "missing_terms" | "interest_unknown" | "evidence_conflict" | "paid_claim_unverified" | "waiting_other_confirmation" | "new_agreement_candidate" | "reschedule_requested" | "deadline_reminder_due" | "partial_repayment" | "fully_repaid" | "correction_received" | "deadline_passed" | "inactive_agreement" | "no_new_facts" | "unrelated_event" | "agreement_unconfirmed" | "event_order_uncertain" | "execution_failed" | "impact_unknown" | "payment_check_required";

export type LoanRole = "lender" | "borrower";

export type LoanSnapshot = {
  "terms_version": number;
  "repayment_version": number;
  "profile_version"?: number | null;
  "latest_event_sequence": number;
  "artifact_hash": string;
  "recipient_ref"?: string | null;
};

export type LoanStatus = "pending_review" | "active" | "completed" | "cancelled";

export type Member = {
  "member_id": string;
  "display_name": string;
};

export type MoneySummary = {
  "unused_value"?: number | null;
  "remaining_installment_principal"?: number | null;
  "next_billing_on"?: string | null;
  "remaining_sessions"?: number | null;
  "basis"?: string;
};

export type Notice = {
  "notice_id": string;
  "business_id"?: string | null;
  "branch_text"?: string | null;
  "channel": NoticeChannel;
  "received_at": string;
  "body": string;
  "content_hash"?: string | null;
  "corrects_notice_id"?: string | null;
};

export type NoticeChannel = "group_chat" | "sms" | "manual" | "replay" | "status_lookup";

export type NoticeClassification = {
  "notice_type": NoticeType;
  "effective_on"?: string | null;
  "ends_on"?: string | null;
  "successor_name"?: string | null;
  "is_official": boolean;
  "evidence_quote": string;
};

export type NoticeType = "closure" | "suspension" | "transfer" | "rumor" | "other";

export type OutboxItem = {
  "outbox_id": string;
  "draft_id": string;
  "route": Route;
  "saved_at": string;
};

export type Pass = {
  "pass_id": string;
  "member": Member;
  "business": Business;
  "contract": Contract;
  "payment": Payment;
  "usage": Usage;
  "resolutions"?: (Resolution)[];
};

export type Payment = {
  "method": PaymentMethod;
  "amount": number;
  "paid_on": string;
  "card_label"?: string | null;
  "installment"?: Installment | null;
};

export type PaymentMethod = "card_installment" | "card_lump_sum" | "bank_transfer" | "cash";

export type PersonalProfile = {
  "owner_id": string;
  "profile_version": number;
  "default_tone"?: Tone | null;
  "preferences"?: (Preference)[];
  "updated_at": string;
};

export type Preference = {
  "ref": AgreementRef;
  "version": number;
  "goal"?: Goal | null;
  "required_by"?: string | null;
  "reminder_enabled"?: boolean | null;
  "reminder_days"?: 0 | 3 | null;
  "tone"?: Tone | null;
  "confirmed_at"?: string | null;
  "updated_at": string;
};

export type ProgressEvent = {
  "step": ProgressStep;
  "case_id"?: string | null;
  "at": string;
  "detail"?: string;
};

export type ProgressStep = "event.received" | "precheck.done" | "contract.read" | "rules.search" | "verify.done" | "draft.ready" | "balance.done" | "case.done" | "case.error";

export type ReasonCode = "backlog_at_start" | "already_resolved" | "duplicate_notice" | "other_branch" | "no_remaining_sessions" | "short_suspension_no_impact" | "not_relevant" | "missing_notice_source" | "missing_contract_info" | "status_conflict" | "citation_not_verified" | "branch_unclear" | "closure_with_remaining" | "correction_received" | "status_closed_no_notice" | "newer_notice_exists" | "all_routes_resolved" | "no_impact" | "no_new_facts" | "unrelated_event" | "semantic_duplicate" | "agreement_unconfirmed" | "event_order_uncertain" | "execution_failed" | "impact_unknown" | "evidence_conflict" | "suspension_affects_agreement" | "succession_notice" | "expiry_shortened";

export type Record = {
  "record_id": string;
  "case_id"?: string | null;
  "kind": RecordKind;
  "at": string;
  "message": string;
  "source_kind"?: "manual" | "replay" | "internal" | null;
};

export type RecordKind = "notice_received" | "decided" | "draft_ready" | "approved" | "rejected" | "invalidated" | "edited" | "mock_sent";

export type Repayment = {
  "repayment_id": string;
  "amount": number;
  "on": string;
  "evidence_ref"?: string | null;
  "principal_applied"?: number | null;
  "interest_applied"?: number | null;
  "status"?: RepaymentStatus;
};

export type RepaymentStatus = "pending" | "confirmed" | "reversed";

export type RequestWriterInput = {
  "case": Case;
  "pass_record": Pass;
  "routes": (Route)[];
  "excluded_routes"?: (ExcludedRoute)[];
  "citations"?: (Citation)[];
  "checklist"?: (string)[];
};

export type RequestWriterOutput = {
  "drafts": (WriterDraft)[];
};

export type Resolution = {
  "kind": ResolutionKind;
  "route": Route;
  "settles_all"?: boolean;
  "recorded_at": string;
  "note"?: string;
};

export type ResolutionKind = "refund_received" | "installment_stopped" | "successor_accepted" | "claim_filed";

export type ResponseChoice = "planned" | "paid_claim" | "reschedule";

export type Route = "card_company" | "business" | "consumer_agency" | "successor" | "guarantor";

export type SourceKind = "manual" | "replay" | "internal";

export type Tone = "warm" | "plain" | "coordinating";

export type Usage = {
  "used_sessions": number | null;
  "last_used_on"?: string | null;
};

export type VersionSnapshot = {
  "notice_hash": string;
  "latest_notice_id": string;
  "contract_version": number;
  "pass_hash": string;
};

export type WriterDraft = {
  "route": Route;
  "title": string;
  "body": string;
  "citation_ids"?: (string)[];
  "evidence"?: (EvidenceItem)[];
  "missing_info"?: (string)[];
};
