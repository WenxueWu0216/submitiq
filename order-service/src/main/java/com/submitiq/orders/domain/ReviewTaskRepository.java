package com.submitiq.orders.domain;

import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;

public interface ReviewTaskRepository extends JpaRepository<ReviewTask, Long> {

    Optional<ReviewTask> findFirstBySubmissionIdAndStatus(String submissionId, ReviewTaskStatus status);

    List<ReviewTask> findBySubmissionIdOrderByIdAsc(String submissionId);

    List<ReviewTask> findByStatusOrderByIdAsc(ReviewTaskStatus status);
}
