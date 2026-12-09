package com.submitiq.orders.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.OffsetDateTime;
import java.util.Arrays;
import java.util.List;

@Entity
@Table(name = "review_task")
public class ReviewTask {

    private static final String SEP = "\n";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "submission_id", nullable = false, length = 64)
    private String submissionId;

    @Column(name = "policy_id")
    private Long policyId;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 8)
    private ReviewPriority priority;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 16)
    private ReviewTaskStatus status;

    @Column(nullable = false, columnDefinition = "TEXT")
    private String reasons;

    @Column(name = "created_at", nullable = false)
    private OffsetDateTime createdAt;

    protected ReviewTask() {
    }

    public ReviewTask(String submissionId, Long policyId, ReviewPriority priority, List<String> reasons) {
        this.submissionId = submissionId;
        this.policyId = policyId;
        this.priority = priority;
        this.status = ReviewTaskStatus.OPEN;
        this.reasons = String.join(SEP, reasons.stream().map(r -> r.replace(SEP, " ")).toList());
        this.createdAt = OffsetDateTime.now();
    }

    public Long getId() {
        return id;
    }

    public String getSubmissionId() {
        return submissionId;
    }

    public Long getPolicyId() {
        return policyId;
    }

    public ReviewPriority getPriority() {
        return priority;
    }

    public ReviewTaskStatus getStatus() {
        return status;
    }

    public List<String> getReasons() {
        return reasons.isEmpty() ? List.of() : Arrays.asList(reasons.split(SEP));
    }

    public OffsetDateTime getCreatedAt() {
        return createdAt;
    }
}
