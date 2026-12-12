package com.yipeng.recorder.controller;

import com.yipeng.recorder.exception.ForbiddenException;
import com.yipeng.recorder.model.User;
import com.yipeng.recorder.response.MarketStatusResponse;
import com.yipeng.recorder.response.MarketStatusResponse.FearGreedPoint;
import com.yipeng.recorder.service.MarketStatusService;
import com.yipeng.recorder.service.UserService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/market-status")
public class MarketStatusController {

    private final MarketStatusService marketStatusService;
    private final UserService userService;

    public MarketStatusController(MarketStatusService marketStatusService, UserService userService) {
        this.marketStatusService = marketStatusService;
        this.userService = userService;
    }

    @GetMapping
    public MarketStatusResponse getMarketStatus() {
        return marketStatusService.getMarketStatus();
    }

    @PostMapping("/fear-greed/refresh")
    public FearGreedPoint refreshFearGreed() {
        User user = userService.findUserFromAuthentication();
        if (user == null || !user.isAdmin()) {
            throw new ForbiddenException();
        }
        return marketStatusService.refreshFearGreedClose();
    }
}
