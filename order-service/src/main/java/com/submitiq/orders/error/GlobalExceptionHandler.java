package com.submitiq.orders.error;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.ConstraintViolationException;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.orm.ObjectOptimisticLockingFailureException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;
import org.springframework.web.servlet.resource.NoResourceFoundException;

@RestControllerAdvice
public class GlobalExceptionHandler {

    private static final Logger log = LoggerFactory.getLogger(GlobalExceptionHandler.class);

    @ExceptionHandler(ApiException.class)
    ResponseEntity<ApiError> api(ApiException ex, HttpServletRequest req) {
        return build(ex.code(), ex.getMessage(), List.of(), ex.context(), req);
    }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    ResponseEntity<ApiError> invalidBody(MethodArgumentNotValidException ex, HttpServletRequest req) {
        List<ApiError.FieldViolation> violations = ex.getBindingResult().getFieldErrors().stream()
                .map(e -> new ApiError.FieldViolation(e.getField(), e.getDefaultMessage(), e.getRejectedValue()))
                .toList();
        List<ApiError.FieldViolation> global = ex.getBindingResult().getGlobalErrors().stream()
                .map(e -> new ApiError.FieldViolation(e.getObjectName(), e.getDefaultMessage(), null))
                .toList();
        List<ApiError.FieldViolation> all = new java.util.ArrayList<>(violations);
        all.addAll(global);
        return build(ErrorCode.VALIDATION_FAILED, "request validation failed", all, Map.of(), req);
    }

    @ExceptionHandler(ConstraintViolationException.class)
    ResponseEntity<ApiError> invalidParam(ConstraintViolationException ex, HttpServletRequest req) {
        List<ApiError.FieldViolation> violations = ex.getConstraintViolations().stream()
                .map(v -> new ApiError.FieldViolation(v.getPropertyPath().toString(), v.getMessage(), v.getInvalidValue()))
                .toList();
        return build(ErrorCode.VALIDATION_FAILED, "request validation failed", violations, Map.of(), req);
    }

    @ExceptionHandler({HttpMessageNotReadableException.class, MethodArgumentTypeMismatchException.class,
            MissingServletRequestParameterException.class})
    ResponseEntity<ApiError> malformed(Exception ex, HttpServletRequest req) {
        String msg = ex instanceof HttpMessageNotReadableException hm && hm.getMostSpecificCause() != null
                ? hm.getMostSpecificCause().getMessage() : ex.getMessage();
        return build(ErrorCode.MALFORMED_REQUEST, truncate(msg), List.of(), Map.of(), req);
    }

    @ExceptionHandler(ObjectOptimisticLockingFailureException.class)
    ResponseEntity<ApiError> concurrent(ObjectOptimisticLockingFailureException ex, HttpServletRequest req) {
        return build(ErrorCode.CONCURRENT_MODIFICATION, "the record was changed by another request; retry",
                List.of(), Map.of(), req);
    }

    @ExceptionHandler(DataIntegrityViolationException.class)
    ResponseEntity<ApiError> integrity(DataIntegrityViolationException ex, HttpServletRequest req) {
        // Unique constraints are checked up front; reaching here means two requests raced.
        return build(ErrorCode.CONCURRENT_MODIFICATION, "conflicting concurrent write; retry", List.of(), Map.of(), req);
    }

    @ExceptionHandler({NoResourceFoundException.class, HttpRequestMethodNotSupportedException.class})
    ResponseEntity<ApiError> notFound(Exception ex, HttpServletRequest req) {
        return build(ErrorCode.MALFORMED_REQUEST, ex.getMessage(), List.of(), Map.of(), req, 404);
    }

    @ExceptionHandler(Exception.class)
    ResponseEntity<ApiError> unexpected(Exception ex, HttpServletRequest req) {
        log.error("unhandled error on {} {}", req.getMethod(), req.getRequestURI(), ex);
        return build(ErrorCode.INTERNAL_ERROR, "internal error", List.of(), Map.of(), req);
    }

    private ResponseEntity<ApiError> build(ErrorCode code, String message, List<ApiError.FieldViolation> violations,
                                           Map<String, Object> context, HttpServletRequest req) {
        return build(code, message, violations, context, req, code.status().value());
    }

    private ResponseEntity<ApiError> build(ErrorCode code, String message, List<ApiError.FieldViolation> violations,
                                           Map<String, Object> context, HttpServletRequest req, int status) {
        ApiError body = new ApiError(code.name(), message, code.retryable(), violations, context,
                req.getRequestURI(), OffsetDateTime.now());
        return ResponseEntity.status(status).body(body);
    }

    private static String truncate(String s) {
        return s == null ? null : (s.length() > 300 ? s.substring(0, 300) + "..." : s);
    }
}
