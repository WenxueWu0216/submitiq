package com.submitiq.orders.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.OffsetDateTime;
import java.util.Locale;

@Entity
@Table(name = "customer")
public class Customer {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 200)
    private String name;

    @Column(name = "normalized_name", nullable = false, length = 200)
    private String normalizedName;

    @Column(length = 9)
    private String fein;

    @Column(length = 2)
    private String state;

    @Column(name = "naics_code", length = 6)
    private String naicsCode;

    @Column(name = "created_at", nullable = false)
    private OffsetDateTime createdAt;

    protected Customer() {
    }

    public Customer(String name, String fein, String state, String naicsCode) {
        this.name = name.trim();
        this.normalizedName = normalizeName(name);
        this.fein = fein;
        this.state = state;
        this.naicsCode = naicsCode;
        this.createdAt = OffsetDateTime.now();
    }

    /** Lowercase, punctuation removed, common legal suffixes dropped: "Acme Storage, L.L.C." -> "acme storage". */
    public static String normalizeName(String name) {
        String s = name.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9& ]", " ").replaceAll("\\s+", " ").trim();
        s = s.replaceAll("\\b(l l c|llc|inc|incorporated|corp|corporation|co|company|ltd|lp|llp)$", "").trim();
        return s;
    }

    public Long getId() {
        return id;
    }

    public String getName() {
        return name;
    }

    public String getNormalizedName() {
        return normalizedName;
    }

    public String getFein() {
        return fein;
    }

    public String getState() {
        return state;
    }

    public String getNaicsCode() {
        return naicsCode;
    }

    public OffsetDateTime getCreatedAt() {
        return createdAt;
    }
}
