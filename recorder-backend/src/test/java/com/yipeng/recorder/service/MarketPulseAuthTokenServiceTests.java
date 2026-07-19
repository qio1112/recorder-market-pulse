package com.yipeng.recorder.service;

import com.yipeng.recorder.model.User;
import io.jsonwebtoken.Claims;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.io.Decoders;
import io.jsonwebtoken.security.Keys;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class MarketPulseAuthTokenServiceTests {

    private static final String SECRET = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=";

    @Test
    void issuedTokenContainsShortLivedAuthenticatedIdentity() {
        User user = mock(User.class);
        when(user.getId()).thenReturn(42L);
        when(user.getUsername()).thenReturn("admin");
        when(user.isAdmin()).thenReturn(true);
        MarketPulseAuthTokenService service = new MarketPulseAuthTokenService(SECRET, SECRET, 120);

        String token = service.issueForUser(user, "llm");
        Claims claims = Jwts.parser()
                .verifyWith(Keys.hmacShaKeyFor(Decoders.BASE64.decode(SECRET)))
                .build()
                .parseSignedClaims(token)
                .getPayload();

        assertEquals("42", claims.getSubject());
        assertEquals("admin", claims.get("username"));
        assertEquals("llm", claims.get("scope"));
        assertTrue(claims.getExpiration().getTime() - claims.getIssuedAt().getTime() <= 120_000);
    }
}
