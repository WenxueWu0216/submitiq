package com.submitiq.orders.api;

import com.submitiq.orders.api.Dtos.CreateReviewTaskRequest;
import com.submitiq.orders.api.Dtos.ReviewTaskResponse;
import com.submitiq.orders.domain.ReviewTaskStatus;
import com.submitiq.orders.service.OrderService;
import jakarta.validation.Valid;
import java.net.URI;
import java.util.List;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/review-tasks")
public class ReviewTaskController {

    private final OrderService service;

    public ReviewTaskController(OrderService service) {
        this.service = service;
    }

    @PostMapping
    public ResponseEntity<ReviewTaskResponse> create(@Valid @RequestBody CreateReviewTaskRequest req) {
        ReviewTaskResponse body = ReviewTaskResponse.of(service.createReviewTask(req));
        return ResponseEntity.created(URI.create("/api/v1/review-tasks/" + body.id())).body(body);
    }

    @GetMapping
    public List<ReviewTaskResponse> list(@RequestParam(required = false) String submissionId,
                                         @RequestParam(required = false) ReviewTaskStatus status) {
        return service.listReviewTasks(submissionId, status).stream().map(ReviewTaskResponse::of).toList();
    }
}
