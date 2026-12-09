package com.submitiq.orders.api;

import com.submitiq.orders.api.Dtos.CreateCustomerRequest;
import com.submitiq.orders.api.Dtos.CustomerResponse;
import com.submitiq.orders.service.OrderService;
import jakarta.validation.Valid;
import java.net.URI;
import java.util.List;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/customers")
public class CustomerController {

    private final OrderService service;

    public CustomerController(OrderService service) {
        this.service = service;
    }

    @PostMapping
    public ResponseEntity<CustomerResponse> create(@Valid @RequestBody CreateCustomerRequest req) {
        CustomerResponse body = CustomerResponse.of(service.createCustomer(req));
        return ResponseEntity.created(URI.create("/api/v1/customers/" + body.id())).body(body);
    }

    @GetMapping("/{id}")
    public CustomerResponse get(@PathVariable Long id) {
        return CustomerResponse.of(service.getCustomer(id));
    }

    @GetMapping("/lookup")
    public List<CustomerResponse> lookup(@RequestParam(required = false) String fein,
                                         @RequestParam(required = false) String name) {
        return service.lookupCustomers(fein, name).stream().map(CustomerResponse::of).toList();
    }
}
