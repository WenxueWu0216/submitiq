package com.submitiq.orders.api;

import com.submitiq.orders.api.Dtos.CreatePolicyRequest;
import com.submitiq.orders.api.Dtos.PageResponse;
import com.submitiq.orders.api.Dtos.PolicyResponse;
import com.submitiq.orders.api.Dtos.StatusChangeResponse;
import com.submitiq.orders.api.Dtos.UpdateStatusRequest;
import com.submitiq.orders.domain.Policy;
import com.submitiq.orders.domain.PolicyStatus;
import com.submitiq.orders.service.OrderService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import java.net.URI;
import java.util.List;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Sort;
import org.springframework.http.ResponseEntity;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@Validated
@RestController
@RequestMapping("/api/v1/policies")
public class PolicyController {

    private final OrderService service;

    public PolicyController(OrderService service) {
        this.service = service;
    }

    @PostMapping
    public ResponseEntity<PolicyResponse> create(@Valid @RequestBody CreatePolicyRequest req) {
        PolicyResponse body = PolicyResponse.of(service.createPolicy(req));
        return ResponseEntity.created(URI.create("/api/v1/policies/" + body.id())).body(body);
    }

    @GetMapping("/{id}")
    public PolicyResponse get(@PathVariable Long id) {
        return PolicyResponse.of(service.getPolicy(id));
    }

    @GetMapping
    public PageResponse<PolicyResponse> list(@RequestParam(required = false) PolicyStatus status,
                                             @RequestParam(required = false) Long customerId,
                                             @RequestParam(required = false) String submissionId,
                                             @RequestParam(defaultValue = "0") @Min(0) int page,
                                             @RequestParam(defaultValue = "50") @Min(1) @Max(200) int size) {
        Page<Policy> p = service.listPolicies(status, customerId, submissionId,
                PageRequest.of(page, size, Sort.by("id")));
        return new PageResponse<>(p.map(PolicyResponse::of).getContent(), page, size, p.getTotalElements(),
                p.getTotalPages());
    }

    @PatchMapping("/{id}/status")
    public PolicyResponse updateStatus(@PathVariable Long id, @Valid @RequestBody UpdateStatusRequest req) {
        return PolicyResponse.of(service.updateStatus(id, req));
    }

    @GetMapping("/{id}/history")
    public List<StatusChangeResponse> history(@PathVariable Long id) {
        return service.history(id).stream().map(StatusChangeResponse::of).toList();
    }
}
