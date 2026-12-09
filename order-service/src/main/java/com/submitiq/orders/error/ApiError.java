package com.submitiq.orders.error;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;

/**
 * Error body for every non-2xx response.
 *
 * @param code      stable error code (see {@link ErrorCode})
 * @param retryable whether repeating the same request may succeed
 * @param context   machine-readable extras, e.g. the existing policyId on DUPLICATE_SUBMISSION
 */
public record ApiError(String code, String message, boolean retryable, List<FieldViolation> violations,
                       Map<String, Object> context, String path, OffsetDateTime timestamp) {

    public record FieldViolation(String field, String message, Object rejectedValue) {
    }
}
