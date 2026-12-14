package com.yipeng.recorder.response;

import com.fasterxml.jackson.annotation.JsonProperty;

import java.util.ArrayList;
import java.util.List;

public class StockNewsSymbolSummaryResponse {

    private String symbol;
    private String summary;
    @JsonProperty("instrument_resolved")
    private boolean instrumentResolved = true;
    @JsonProperty("rate_limited")
    private boolean rateLimited;
    @JsonProperty("article_count")
    private Integer articleCount;
    private List<StockNewsArticleResponse> articles = new ArrayList<>();
    @JsonProperty("searched_with")
    private List<String> searchedWith = List.of();
    @JsonProperty("unavailable_searches")
    private List<String> unavailableSearches = List.of();

    public List<String> getSearchedWith() {
        return searchedWith;
    }

    public List<String> getUnavailableSearches() {
        return unavailableSearches;
    }

    public String getSymbol() {
        return symbol;
    }

    public void setSymbol(String symbol) {
        this.symbol = symbol;
    }

    public String getSummary() {
        return summary;
    }

    public void setSummary(String summary) {
        this.summary = summary;
    }

    public boolean isInstrumentResolved() {
        return instrumentResolved;
    }

    public boolean isRateLimited() {
        return rateLimited;
    }

    public void setInstrumentResolved(boolean instrumentResolved) {
        this.instrumentResolved = instrumentResolved;
    }

    public Integer getArticleCount() {
        return articleCount;
    }

    public void setArticleCount(Integer articleCount) {
        this.articleCount = articleCount;
    }

    public List<StockNewsArticleResponse> getArticles() {
        return articles;
    }

    public void setArticles(List<StockNewsArticleResponse> articles) {
        this.articles = articles;
    }
}
