package com.yipeng.recorder.job;

import com.yipeng.recorder.model.JobExecution;
import com.yipeng.recorder.repository.JobExecutionRepository;
import com.yipeng.recorder.repository.RecordRepository;
import com.yipeng.recorder.service.QdrantEmbeddingService;
import com.yipeng.recorder.utils.JobStatus;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class QdrantConsistencyCheckJobHandlerTests {

    @Test
    void reportsMissingAndStaleRecordEmbeddings() {
        RecordRepository recordRepository = mock(RecordRepository.class);
        JobExecutionRepository jobExecutionRepository = mock(JobExecutionRepository.class);
        QdrantEmbeddingService qdrantEmbeddingService = mock(QdrantEmbeddingService.class);
        QdrantConsistencyCheckJobHandler handler = new QdrantConsistencyCheckJobHandler(
                recordRepository,
                jobExecutionRepository,
                qdrantEmbeddingService
        );
        when(recordRepository.findAllRecordIds()).thenReturn(List.of(1L, 2L));
        when(qdrantEmbeddingService.listRecordIds()).thenReturn(Set.of("1", "99"));
        when(jobExecutionRepository.findTop50ByOrderByCreatedAtDesc()).thenReturn(List.of());

        JobCheckException exception = assertThrows(JobCheckException.class, () -> handler.run(null));

        assertEquals(
                "Qdrant consistency check: 2 records, 1 missing, 1 stale, 0 failed checks, 0 failed update jobs.",
                exception.getMessage()
        );
        assertEquals(1, exception.getDetails().get("missingCount"));
        assertEquals(1, exception.getDetails().get("staleCount"));
        assertEquals(0, exception.getDetails().get("failedCheckCount"));
    }

    @Test
    void returnsSuccessWhenQdrantMatchesBackendDespiteHistoricalJobFailure() {
        RecordRepository recordRepository = mock(RecordRepository.class);
        JobExecutionRepository jobExecutionRepository = mock(JobExecutionRepository.class);
        QdrantEmbeddingService qdrantEmbeddingService = mock(QdrantEmbeddingService.class);
        QdrantConsistencyCheckJobHandler handler = new QdrantConsistencyCheckJobHandler(
                recordRepository,
                jobExecutionRepository,
                qdrantEmbeddingService
        );
        when(recordRepository.findAllRecordIds()).thenReturn(List.of(1L, 2L));
        when(qdrantEmbeddingService.listRecordIds()).thenReturn(Set.of("1", "2"));
        JobExecution failedUpsert = new JobExecution();
        failedUpsert.setStatus(JobStatus.FAILED);
        failedUpsert.setJobType(JobType.QDRANT_RECORD_UPSERT);
        when(jobExecutionRepository.findTop50ByOrderByCreatedAtDesc()).thenReturn(List.of(failedUpsert));

        JobResult result = handler.run(null);

        assertEquals(0, result.details().get("missingCount"));
        assertEquals(0, result.details().get("staleCount"));
        assertEquals(1L, result.details().get("failedUpsertDeleteCount"));
        assertEquals(true, result.details().get("qdrantReachable"));
    }

    @Test
    void reportsFailureWhenQdrantCannotBeReached() {
        RecordRepository recordRepository = mock(RecordRepository.class);
        JobExecutionRepository jobExecutionRepository = mock(JobExecutionRepository.class);
        QdrantEmbeddingService qdrantEmbeddingService = mock(QdrantEmbeddingService.class);
        QdrantConsistencyCheckJobHandler handler = new QdrantConsistencyCheckJobHandler(
                recordRepository,
                jobExecutionRepository,
                qdrantEmbeddingService
        );
        when(recordRepository.findAllRecordIds()).thenReturn(List.of());
        when(qdrantEmbeddingService.listRecordIds()).thenThrow(new RuntimeException("connection refused"));
        when(jobExecutionRepository.findTop50ByOrderByCreatedAtDesc()).thenReturn(List.of());

        JobCheckException exception = assertThrows(JobCheckException.class, () -> handler.run(null));

        assertEquals(false, exception.getDetails().get("qdrantReachable"));
        assertEquals(0, exception.getDetails().get("missingCount"));
        assertEquals(0, exception.getDetails().get("staleCount"));
    }
}
