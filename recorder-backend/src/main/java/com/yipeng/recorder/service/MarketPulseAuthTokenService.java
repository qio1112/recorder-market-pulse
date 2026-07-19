package com.yipeng.recorder.service;

import com.yipeng.recorder.model.User;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.io.Decoders;
import io.jsonwebtoken.security.Keys;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import javax.crypto.SecretKey;
import java.time.Instant;
import java.util.Date;

@Service
public class MarketPulseAuthTokenService {

    private static final String ISSUER = "recorder-backend";
    private static final String AUDIENCE = "market-pulse";

    private final SecretKey signingKey;
    private final long ttlSeconds;

    public MarketPulseAuthTokenService(
            @Value("${market.pulse.auth.secret:}") String serviceSecret,
            @Value("${jwt.secret}") String jwtSecret,
            @Value("${market.pulse.auth.ttl-seconds:120}") long ttlSeconds) {
        String base64Secret = serviceSecret == null || serviceSecret.isBlank() ? jwtSecret : serviceSecret;
        this.signingKey = Keys.hmacShaKeyFor(Decoders.BASE64.decode(base64Secret));
        this.ttlSeconds = Math.max(30, Math.min(ttlSeconds, 300));
    }

    public String issueForUser(User user, String scope) {
        if (user == null) {
            throw new IllegalArgumentException("User is required for a Market Pulse auth token");
        }
        String subject = user.getId() == null ? user.getUsername() : user.getId().toString();
        return issue(subject, user.getUsername(), user.isAdmin(), scope);
    }

    public String issueSystemToken(String scope) {
        return issue("system", "recorder-backend", true, scope);
    }

    private String issue(String subject, String username, boolean admin, String scope) {
        Instant now = Instant.now();
        return Jwts.builder()
                .issuer(ISSUER)
                .audience().add(AUDIENCE).and()
                .subject(subject)
                .claim("username", username)
                .claim("admin", admin)
                .claim("scope", scope)
                .issuedAt(Date.from(now))
                .expiration(Date.from(now.plusSeconds(ttlSeconds)))
                .signWith(signingKey, Jwts.SIG.HS256)
                .compact();
    }
}
