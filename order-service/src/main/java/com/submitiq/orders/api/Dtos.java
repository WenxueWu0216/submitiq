package com.submitiq.orders.api;

import com.submitiq.orders.domain.AppetiteDecision;
import com.submitiq.orders.domain.Customer;
import com.submitiq.orders.domain.Policy;
import com.submitiq.orders.domain.PolicyStatus;
import com.submitiq.orders.domain.ReviewPriority;
import com.submitiq.orders.domain.ReviewTask;
import com.submitiq.orders.domain.StatusChange;
import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.List;

/** Request and response bodies. Requests are validated with Bean Validation; violations become VALIDATION_FAILED. */
public final class Dtos {

    private Dtos() {
    }

    public static final String SUBMISSION_ID = "[A-Za-z0-9_.-]{1,64}";

    public record CreateCustomerRequest(
            @NotBlank @Size(max = 200) String name,
            @Pattern(regexp = "\\d{2}-?\\d{7}", message = "FEIN must be 9 digits, optionally NN-NNNNNNN") String fein,
            @Pattern(regexp = "[A-Z]{2}", message = "state must be a 2-letter code") String state,
            @Pattern(regexp = "\\d{6}", message = "NAICS code must be 6 digits") String naicsCode) {
    }

    public record CustomerResponse(Long id, String customerNumber, String name, String fein, String state,
                                   String naicsCode, OffsetDateTime createdAt) {
        static CustomerResponse of(Customer c) {
            return new CustomerResponse(c.getId(), String.format("CUS-%06d", c.getId()), c.getName(), c.getFein(),
                    c.getState(), c.getNaicsCode(), c.getCreatedAt());
        }
    }

    public record CreatePolicyRequest(
            @NotBlank @Pattern(regexp = SUBMISSION_ID) String submissionId,
            @NotNull Long customerId,
            @NotNull LocalDate effectiveDate,
            LocalDate expirationDate,
            @NotNull @Positive @DecimalMax(value = "10000000000", message = "TIV above 10 billion is not plausible")
            BigDecimal totalInsuredValue,
            @Min(1) @Max(10000) Integer locationCount,
            @NotNull AppetiteDecision appetiteDecision,
            @DecimalMin("0.0") @DecimalMax("1.0") Double extractionConfidence) {

        @AssertTrue(message = "expirationDate must be after effectiveDate")
        public boolean isDateRangeValid() {
            return expirationDate == null || effectiveDate == null || expirationDate.isAfter(effectiveDate);
        }
    }

    public record PolicyResponse(Long id, String policyNumber, String submissionId, Long customerId,
                                 String customerName, LocalDate effectiveDate, LocalDate expirationDate,
                                 BigDecimal totalInsuredValue, Integer locationCount,
                                 AppetiteDecision appetiteDecision, Double extractionConfidence, PolicyStatus status,
                                 String statusReason, long version, OffsetDateTime createdAt,
                                 OffsetDateTime updatedAt) {
        static PolicyResponse of(Policy p) {
            return new PolicyResponse(p.getId(), p.getPolicyNumber(), p.getSubmissionId(), p.getCustomer().getId(),
                    p.getCustomer().getName(), p.getEffectiveDate(), p.getExpirationDate(), p.getTotalInsuredValue(),
                    p.getLocationCount(), p.getAppetiteDecision(), p.getExtractionConfidence(), p.getStatus(),
                    p.getStatusReason(), p.getVersion(), p.getCreatedAt(), p.getUpdatedAt());
        }
    }

    public record UpdateStatusRequest(
            @NotNull PolicyStatus status,
            @Size(max = 500) String reason,
            Long expectedVersion) {
    }

    public record StatusChangeResponse(PolicyStatus fromStatus, PolicyStatus toStatus, String reason,
                                       OffsetDateTime changedAt) {
        static StatusChangeResponse of(StatusChange s) {
            return new StatusChangeResponse(s.getFromStatus(), s.getToStatus(), s.getReason(), s.getChangedAt());
        }
    }

    public record CreateReviewTaskRequest(
            @NotBlank @Pattern(regexp = SUBMISSION_ID) String submissionId,
            Long policyId,
            @NotEmpty @Size(max = 50) List<@NotBlank @Size(max = 500) String> reasons,
            ReviewPriority priority) {
    }

    public record ReviewTaskResponse(Long id, String submissionId, Long policyId, ReviewPriority priority,
                                     String status, List<String> reasons, OffsetDateTime createdAt) {
        static ReviewTaskResponse of(ReviewTask t) {
            return new ReviewTaskResponse(t.getId(), t.getSubmissionId(), t.getPolicyId(), t.getPriority(),
                    t.getStatus().name(), t.getReasons(), t.getCreatedAt());
        }
    }

    public record PageResponse<T>(List<T> items, int page, int size, long totalItems, int totalPages) {
    }
}
