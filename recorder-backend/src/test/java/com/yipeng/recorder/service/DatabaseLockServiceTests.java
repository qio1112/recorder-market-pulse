package com.yipeng.recorder.service;

import com.yipeng.recorder.model.ApplicationLock;
import com.yipeng.recorder.repository.ApplicationLockRepository;
import org.junit.jupiter.api.Test;
import org.mockito.InOrder;

import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class DatabaseLockServiceTests {

    @Test
    void createsNamedLockBeforeAcquiringIt() {
        ApplicationLockRepository repository = mock(ApplicationLockRepository.class);
        DatabaseLockService service = new DatabaseLockService(repository);
        when(repository.findByLockNameForUpdate("stock-update"))
                .thenReturn(Optional.of(new ApplicationLock("stock-update")));

        service.acquireLock("stock-update");

        InOrder order = inOrder(repository);
        order.verify(repository).createIfMissing("stock-update");
        order.verify(repository).findByLockNameForUpdate("stock-update");
    }

    @Test
    void rejectsInvalidLockNamesWithoutCallingDatabase() {
        ApplicationLockRepository repository = mock(ApplicationLockRepository.class);
        DatabaseLockService service = new DatabaseLockService(repository);

        assertThrows(IllegalArgumentException.class, () -> service.acquireLock(" "));
        assertThrows(IllegalArgumentException.class, () -> service.acquireLock("x".repeat(129)));

        verify(repository, never()).createIfMissing(org.mockito.ArgumentMatchers.anyString());
        verify(repository, never()).findByLockNameForUpdate(org.mockito.ArgumentMatchers.anyString());
    }
}
