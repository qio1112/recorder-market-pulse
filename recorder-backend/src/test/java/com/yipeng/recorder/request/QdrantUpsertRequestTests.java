package com.yipeng.recorder.request;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class QdrantUpsertRequestTests {

    @Test
    void serializesVisibilityOnlyAsIsPublic() throws Exception {
        QdrantUpsertRequest request = new QdrantUpsertRequest(
                "218",
                "42",
                true,
                "record content",
                List.of("AAPL"),
                "Record title",
                null,
                null,
                "records_chunks"
        );

        JsonNode json = new ObjectMapper().readTree(new ObjectMapper().writeValueAsString(request));

        assertTrue(json.get("is_public").asBoolean());
        assertFalse(json.has("public"));
    }
}
