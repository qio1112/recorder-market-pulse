package com.yipeng.recorder.request.job;

import java.util.List;

public record JobSymbolEdit(String version, List<String> original, List<String> symbols, List<String> selected) {
}
