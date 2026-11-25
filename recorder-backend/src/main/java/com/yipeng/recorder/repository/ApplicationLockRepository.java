package com.yipeng.recorder.repository;

import com.yipeng.recorder.model.ApplicationLock;
import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.Optional;

public interface ApplicationLockRepository extends JpaRepository<ApplicationLock, String> {

    @Modifying
    @Query(
            value = "INSERT IGNORE INTO application_lock (lock_name) VALUES (:lockName)",
            nativeQuery = true
    )
    int createIfMissing(@Param("lockName") String lockName);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("SELECT applicationLock FROM ApplicationLock applicationLock WHERE applicationLock.lockName = :lockName")
    Optional<ApplicationLock> findByLockNameForUpdate(@Param("lockName") String lockName);
}
