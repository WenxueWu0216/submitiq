package com.submitiq.orders.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.submitiq.orders.error.ApiError;
import com.submitiq.orders.error.ErrorCode;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Test hook for client retry logic, off unless orderservice.fault-injection.enabled=true.
 * A request with {@code X-Fault-Inject: n} and {@code Idempotency-Key: k} fails with 503 the first n times
 * key k is seen on that path; later attempts go through.
 */
@Component
@ConditionalOnProperty(name = "orderservice.fault-injection.enabled", havingValue = "true")
public class FaultInjectionFilter extends OncePerRequestFilter {

    private final Map<String, AtomicInteger> seen = new ConcurrentHashMap<>();
    private final ObjectMapper mapper;

    public FaultInjectionFilter(ObjectMapper mapper) {
        this.mapper = mapper;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        String header = req.getHeader("X-Fault-Inject");
        String key = req.getHeader("Idempotency-Key");
        if (header != null && key != null) {
            int failures = parse(header);
            int attempt = seen.computeIfAbsent(req.getMethod() + " " + req.getRequestURI() + " " + key,
                    k -> new AtomicInteger()).incrementAndGet();
            if (attempt <= failures) {
                ApiError body = new ApiError(ErrorCode.SERVICE_UNAVAILABLE.name(),
                        "injected failure " + attempt + " of " + failures, true, List.of(),
                        Map.of("attempt", attempt), req.getRequestURI(), OffsetDateTime.now());
                res.setStatus(503);
                res.setHeader("Retry-After", "0");
                res.setContentType(MediaType.APPLICATION_JSON_VALUE);
                mapper.writeValue(res.getOutputStream(), body);
                return;
            }
        }
        chain.doFilter(req, res);
    }

    private static int parse(String s) {
        try {
            return Math.max(0, Math.min(10, Integer.parseInt(s.trim())));
        } catch (NumberFormatException e) {
            return 0;
        }
    }
}
