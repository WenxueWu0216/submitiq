package com.submitiq.orders.error;

import org.springframework.http.HttpStatus;

/** Stable, machine-readable error codes. Clients branch on these, never on message text. */
public enum ErrorCode {
    VALIDATION_FAILED(HttpStatus.BAD_REQUEST, false),
    MALFORMED_REQUEST(HttpStatus.BAD_REQUEST, false),
    CUSTOMER_NOT_FOUND(HttpStatus.NOT_FOUND, false),
    POLICY_NOT_FOUND(HttpStatus.NOT_FOUND, false),
    DUPLICATE_CUSTOMER(HttpStatus.CONFLICT, false),
    DUPLICATE_SUBMISSION(HttpStatus.CONFLICT, false),
    INVALID_STATUS_TRANSITION(HttpStatus.CONFLICT, false),
    CONCURRENT_MODIFICATION(HttpStatus.CONFLICT, true),
    SERVICE_UNAVAILABLE(HttpStatus.SERVICE_UNAVAILABLE, true),
    INTERNAL_ERROR(HttpStatus.INTERNAL_SERVER_ERROR, true);

    private final HttpStatus status;
    private final boolean retryable;

    ErrorCode(HttpStatus status, boolean retryable) {
        this.status = status;
        this.retryable = retryable;
    }

    public HttpStatus status() {
        return status;
    }

    public boolean retryable() {
        return retryable;
    }
}
