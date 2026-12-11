package com.submitiq.orders.domain;

import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;

public interface CustomerRepository extends JpaRepository<Customer, Long> {

    Optional<Customer> findByFein(String fein);

    List<Customer> findByNormalizedNameOrderByIdAsc(String normalizedName);
}
