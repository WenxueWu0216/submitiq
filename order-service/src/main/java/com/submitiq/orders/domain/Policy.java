package com.submitiq.orders.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.FetchType;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;
import jakarta.persistence.Version;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.OffsetDateTime;

@Entity
@Table(name = "policy")
public class Policy {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "submission_id", nullable = false, length = 64, unique = true)
    private String submissionId;

    @ManyToOne(fetch = FetchType.EAGER, optional = false)
    @JoinColumn(name = "customer_id")
    private Customer customer;

    @Column(name = "effective_date", nullable = false)
    private LocalDate effectiveDate;

    @Column(name = "expiration_date")
    private LocalDate expirationDate;

    @Column(name = "total_insured_value", nullable = false, precision = 15, scale = 2)
    private BigDecimal totalInsuredValue;

    @Column(name = "location_count")
    private Integer locationCount;

    @Enumerated(EnumType.STRING)
    @Column(name = "appetite_decision", nullable = false, length = 16)
    private AppetiteDecision appetiteDecision;

    @Column(name = "extraction_confidence")
    private Double extractionConfidence;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 16)
    private PolicyStatus status;

    @Column(name = "status_reason", length = 500)
    private String statusReason;

    @Column(name = "created_at", nullable = false)
    private OffsetDateTime createdAt;

    @Column(name = "updated_at", nullable = false)
    private OffsetDateTime updatedAt;

    @Version
    private long version;

    protected Policy() {
    }

    public Policy(String submissionId, Customer customer, LocalDate effectiveDate, LocalDate expirationDate,
                  BigDecimal totalInsuredValue, Integer locationCount, AppetiteDecision appetiteDecision,
                  Double extractionConfidence) {
        this.submissionId = submissionId;
        this.customer = customer;
        this.effectiveDate = effectiveDate;
        this.expirationDate = expirationDate;
        this.totalInsuredValue = totalInsuredValue;
        this.locationCount = locationCount;
        this.appetiteDecision = appetiteDecision;
        this.extractionConfidence = extractionConfidence;
        this.status = PolicyStatus.SUBMITTED;
        this.createdAt = OffsetDateTime.now();
        this.updatedAt = this.createdAt;
    }

    public void moveTo(PolicyStatus next, String reason) {
        this.status = next;
        this.statusReason = reason;
        this.updatedAt = OffsetDateTime.now();
    }

    public String getPolicyNumber() {
        return id == null ? null : String.format("POL-%06d", id);
    }

    public Long getId() {
        return id;
    }

    public String getSubmissionId() {
        return submissionId;
    }

    public Customer getCustomer() {
        return customer;
    }

    public LocalDate getEffectiveDate() {
        return effectiveDate;
    }

    public LocalDate getExpirationDate() {
        return expirationDate;
    }

    public BigDecimal getTotalInsuredValue() {
        return totalInsuredValue;
    }

    public Integer getLocationCount() {
        return locationCount;
    }

    public AppetiteDecision getAppetiteDecision() {
        return appetiteDecision;
    }

    public Double getExtractionConfidence() {
        return extractionConfidence;
    }

    public PolicyStatus getStatus() {
        return status;
    }

    public String getStatusReason() {
        return statusReason;
    }

    public OffsetDateTime getCreatedAt() {
        return createdAt;
    }

    public OffsetDateTime getUpdatedAt() {
        return updatedAt;
    }

    public long getVersion() {
        return version;
    }
}
