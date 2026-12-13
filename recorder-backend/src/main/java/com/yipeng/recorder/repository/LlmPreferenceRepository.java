package com.yipeng.recorder.repository;

import com.yipeng.recorder.model.LlmPreference;
import org.springframework.data.jpa.repository.JpaRepository;

public interface LlmPreferenceRepository extends JpaRepository<LlmPreference, String> {
}
