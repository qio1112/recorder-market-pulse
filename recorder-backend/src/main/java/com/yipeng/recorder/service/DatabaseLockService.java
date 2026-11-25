package com.yipeng.recorder.service;

import com.yipeng.recorder.repository.ApplicationLockRepository;
import org.apache.commons.lang3.StringUtils;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

@Service
public class DatabaseLockService {

    private static final int MAX_LOCK_NAME_LENGTH = 128;

    private final ApplicationLockRepository applicationLockRepository;

    public DatabaseLockService(ApplicationLockRepository applicationLockRepository) {
        this.applicationLockRepository = applicationLockRepository;
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void acquireLock(String lockName) {
        if (StringUtils.isBlank(lockName) || lockName.length() > MAX_LOCK_NAME_LENGTH) {
            throw new IllegalArgumentException("Database lock name must contain 1 to 128 characters.");
        }
        applicationLockRepository.createIfMissing(lockName);
        applicationLockRepository.findByLockNameForUpdate(lockName)
                .orElseThrow(() -> new IllegalStateException("Unable to acquire database lock: " + lockName));
    }
}
