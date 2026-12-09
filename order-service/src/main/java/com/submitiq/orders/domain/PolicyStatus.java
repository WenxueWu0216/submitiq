package com.submitiq.orders.domain;

import java.util.EnumSet;
import java.util.Set;

/**
 * Lifecycle of a policy record. Allowed moves:
 * SUBMITTED -> APPROVED | PENDING_REVIEW | DECLINED
 * PENDING_REVIEW -> APPROVED | DECLINED
 * APPROVED -> BOUND | PENDING_REVIEW
 * DECLINED and BOUND are final.
 */
public enum PolicyStatus {
    SUBMITTED, PENDING_REVIEW, APPROVED, DECLINED, BOUND;

    public Set<PolicyStatus> allowedNext() {
        return switch (this) {
            case SUBMITTED -> EnumSet.of(APPROVED, PENDING_REVIEW, DECLINED);
            case PENDING_REVIEW -> EnumSet.of(APPROVED, DECLINED);
            case APPROVED -> EnumSet.of(BOUND, PENDING_REVIEW);
            case DECLINED, BOUND -> EnumSet.noneOf(PolicyStatus.class);
        };
    }

    public boolean canMoveTo(PolicyStatus next) {
        return allowedNext().contains(next);
    }
}
