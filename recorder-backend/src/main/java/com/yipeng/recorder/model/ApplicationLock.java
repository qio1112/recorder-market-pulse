package com.yipeng.recorder.model;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

@Entity
@Table(name = "application_lock")
public class ApplicationLock {

    @Id
    @Column(name = "lock_name", nullable = false, length = 128)
    private String lockName;

    protected ApplicationLock() {
    }

    public ApplicationLock(String lockName) {
        this.lockName = lockName;
    }

    public String getLockName() {
        return lockName;
    }
}
