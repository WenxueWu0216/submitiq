package com.submitiq.orders.service;

import com.submitiq.orders.api.Dtos.CreateCustomerRequest;
import com.submitiq.orders.api.Dtos.CreatePolicyRequest;
import com.submitiq.orders.api.Dtos.CreateReviewTaskRequest;
import com.submitiq.orders.api.Dtos.UpdateStatusRequest;
import com.submitiq.orders.domain.Customer;
import com.submitiq.orders.domain.CustomerRepository;
import com.submitiq.orders.domain.Policy;
import com.submitiq.orders.domain.PolicyRepository;
import com.submitiq.orders.domain.PolicyStatus;
import com.submitiq.orders.domain.ReviewPriority;
import com.submitiq.orders.domain.ReviewTask;
import com.submitiq.orders.domain.ReviewTaskRepository;
import com.submitiq.orders.domain.ReviewTaskStatus;
import com.submitiq.orders.domain.StatusChange;
import com.submitiq.orders.domain.StatusChangeRepository;
import com.submitiq.orders.error.ApiException;
import com.submitiq.orders.error.ErrorCode;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.domain.Specification;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class OrderService {

    private final CustomerRepository customers;
    private final PolicyRepository policies;
    private final StatusChangeRepository history;
    private final ReviewTaskRepository reviewTasks;

    public OrderService(CustomerRepository customers, PolicyRepository policies, StatusChangeRepository history,
                        ReviewTaskRepository reviewTasks) {
        this.customers = customers;
        this.policies = policies;
        this.history = history;
        this.reviewTasks = reviewTasks;
    }

    // ------------------------------------------------------------------ customers

    @Transactional
    public Customer createCustomer(CreateCustomerRequest req) {
        String fein = digits(req.fein());
        if (fein != null) {
            customers.findByFein(fein).ifPresent(existing -> {
                throw new ApiException(ErrorCode.DUPLICATE_CUSTOMER, "a customer with this FEIN already exists",
                        Map.of("customerId", existing.getId()));
            });
        }
        return customers.save(new Customer(req.name(), fein, req.state(), req.naicsCode()));
    }

    @Transactional(readOnly = true)
    public Customer getCustomer(Long id) {
        return customers.findById(id).orElseThrow(() ->
                new ApiException(ErrorCode.CUSTOMER_NOT_FOUND, "no customer with id " + id));
    }

    /** FEIN is an exact identifier; a name matches after normalization ("Acme, LLC" = "ACME LLC"). */
    @Transactional(readOnly = true)
    public List<Customer> lookupCustomers(String fein, String name) {
        if (fein == null && name == null) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "give fein or name");
        }
        List<Customer> out = new ArrayList<>();
        if (fein != null) {
            customers.findByFein(digits(fein)).ifPresent(out::add);
        }
        if (out.isEmpty() && name != null) {
            out.addAll(customers.findByNormalizedNameOrderByIdAsc(Customer.normalizeName(name)));
        }
        if (out.isEmpty()) {
            throw new ApiException(ErrorCode.CUSTOMER_NOT_FOUND, "no customer matches",
                    Map.of("fein", String.valueOf(fein), "name", String.valueOf(name)));
        }
        return out;
    }

    // ------------------------------------------------------------------ policies

    /**
     * Create a policy record in SUBMITTED. submissionId is the idempotency key: a second create for the same
     * submission returns DUPLICATE_SUBMISSION with the existing policyId, so a client retrying after a timeout
     * never creates two records.
     */
    @Transactional
    public Policy createPolicy(CreatePolicyRequest req) {
        policies.findBySubmissionId(req.submissionId()).ifPresent(existing -> {
            throw new ApiException(ErrorCode.DUPLICATE_SUBMISSION, "a policy already exists for this submission",
                    Map.of("policyId", existing.getId(), "status", existing.getStatus().name()));
        });
        Customer customer = getCustomer(req.customerId());
        Policy p = policies.save(new Policy(req.submissionId(), customer, req.effectiveDate(), req.expirationDate(),
                req.totalInsuredValue(), req.locationCount(), req.appetiteDecision(), req.extractionConfidence()));
        history.save(new StatusChange(p.getId(), null, p.getStatus(), "created"));
        return p;
    }

    @Transactional(readOnly = true)
    public Policy getPolicy(Long id) {
        return policies.findById(id).orElseThrow(() ->
                new ApiException(ErrorCode.POLICY_NOT_FOUND, "no policy with id " + id));
    }

    @Transactional(readOnly = true)
    public Page<Policy> listPolicies(PolicyStatus status, Long customerId, String submissionId, Pageable page) {
        Specification<Policy> spec = (root, q, cb) -> cb.conjunction();
        if (status != null) {
            spec = spec.and((root, q, cb) -> cb.equal(root.get("status"), status));
        }
        if (customerId != null) {
            spec = spec.and((root, q, cb) -> cb.equal(root.get("customer").get("id"), customerId));
        }
        if (submissionId != null) {
            spec = spec.and((root, q, cb) -> cb.equal(root.get("submissionId"), submissionId));
        }
        return policies.findAll(spec, page);
    }

    /**
     * Move a policy to a new status. Setting the status it already has is a no-op (safe to retry);
     * a move the lifecycle does not allow is INVALID_STATUS_TRANSITION.
     */
    @Transactional
    public Policy updateStatus(Long id, UpdateStatusRequest req) {
        Policy p = getPolicy(id);
        if (req.expectedVersion() != null && req.expectedVersion() != p.getVersion()) {
            throw new ApiException(ErrorCode.CONCURRENT_MODIFICATION, "version mismatch",
                    Map.of("currentVersion", p.getVersion()));
        }
        if (p.getStatus() == req.status()) {
            return p;
        }
        if (!p.getStatus().canMoveTo(req.status())) {
            throw new ApiException(ErrorCode.INVALID_STATUS_TRANSITION,
                    "cannot move from " + p.getStatus() + " to " + req.status(),
                    Map.of("currentStatus", p.getStatus().name(),
                            "allowed", p.getStatus().allowedNext().stream().map(Enum::name).toList()));
        }
        PolicyStatus from = p.getStatus();
        p.moveTo(req.status(), req.reason());
        history.save(new StatusChange(p.getId(), from, req.status(), req.reason()));
        return policies.saveAndFlush(p);
    }

    @Transactional(readOnly = true)
    public List<StatusChange> history(Long id) {
        getPolicy(id);
        return history.findByPolicyIdOrderByIdAsc(id);
    }

    // ------------------------------------------------------------------ review tasks

    /** At most one OPEN task per submission: a repeated create returns the open task (idempotent). */
    @Transactional
    public ReviewTask createReviewTask(CreateReviewTaskRequest req) {
        if (req.policyId() != null) {
            Policy p = getPolicy(req.policyId());
            if (!p.getSubmissionId().equals(req.submissionId())) {
                throw new ApiException(ErrorCode.VALIDATION_FAILED, "policy belongs to another submission",
                        Map.of("policySubmissionId", p.getSubmissionId()));
            }
        }
        Optional<ReviewTask> open = reviewTasks.findFirstBySubmissionIdAndStatus(req.submissionId(),
                ReviewTaskStatus.OPEN);
        if (open.isPresent()) {
            return open.get();
        }
        ReviewPriority priority = req.priority() == null ? ReviewPriority.NORMAL : req.priority();
        return reviewTasks.save(new ReviewTask(req.submissionId(), req.policyId(), priority, req.reasons()));
    }

    @Transactional(readOnly = true)
    public List<ReviewTask> listReviewTasks(String submissionId, ReviewTaskStatus status) {
        if (submissionId != null) {
            return reviewTasks.findBySubmissionIdOrderByIdAsc(submissionId).stream()
                    .filter(t -> status == null || t.getStatus() == status).toList();
        }
        return status == null ? reviewTasks.findAll() : reviewTasks.findByStatusOrderByIdAsc(status);
    }

    private static String digits(String s) {
        if (s == null) {
            return null;
        }
        String d = s.replaceAll("\\D", "");
        return d.isEmpty() ? null : d;
    }
}
