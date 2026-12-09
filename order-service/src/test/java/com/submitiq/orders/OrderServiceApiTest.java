package com.submitiq.orders;

import static org.hamcrest.Matchers.hasItem;
import static org.hamcrest.Matchers.hasSize;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
class OrderServiceApiTest {

    @Autowired
    MockMvc mvc;

    @Autowired
    ObjectMapper mapper;

    private ResultActions postJson(String url, String body) throws Exception {
        return mvc.perform(post(url).contentType(MediaType.APPLICATION_JSON).content(body));
    }

    private long createCustomer(String name, String fein) throws Exception {
        String body = postJson("/api/v1/customers",
                "{\"name\":\"" + name + "\",\"fein\":\"" + fein + "\",\"state\":\"TX\"}")
                .andExpect(status().isCreated()).andReturn().getResponse().getContentAsString();
        return mapper.readTree(body).get("id").asLong();
    }

    private static String fein() {
        long n = Math.abs(UUID.randomUUID().getMostSignificantBits()) % 1_000_000_000L;
        return String.format("%09d", n);
    }

    private static String sub() {
        return "sub-" + UUID.randomUUID().toString().substring(0, 8);
    }

    private String policyJson(String submissionId, long customerId) {
        return "{\"submissionId\":\"" + submissionId + "\",\"customerId\":" + customerId
                + ",\"effectiveDate\":\"2026-07-01\",\"expirationDate\":\"2027-07-01\","
                + "\"totalInsuredValue\":4250000,\"locationCount\":2,\"appetiteDecision\":\"ACCEPT\","
                + "\"extractionConfidence\":0.93}";
    }

    @Test
    void createPolicyThenApproveAndList() throws Exception {
        long cid = createCustomer("Lone Star Storage, LLC", fein());
        String s = sub();
        String body = postJson("/api/v1/policies", policyJson(s, cid))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.status").value("SUBMITTED"))
                .andExpect(jsonPath("$.policyNumber").exists())
                .andReturn().getResponse().getContentAsString();
        long pid = mapper.readTree(body).get("id").asLong();

        mvc.perform(patch("/api/v1/policies/" + pid + "/status").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"APPROVED\",\"reason\":\"auto-approved\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("APPROVED"));

        mvc.perform(get("/api/v1/policies").param("submissionId", s))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items", hasSize(1)))
                .andExpect(jsonPath("$.items[0].status").value("APPROVED"));

        mvc.perform(get("/api/v1/policies/" + pid + "/history"))
                .andExpect(jsonPath("$", hasSize(2)))
                .andExpect(jsonPath("$[1].toStatus").value("APPROVED"));
    }

    @Test
    void duplicateSubmissionIsRejectedWithExistingId() throws Exception {
        long cid = createCustomer("Dup Test Co", fein());
        String s = sub();
        postJson("/api/v1/policies", policyJson(s, cid)).andExpect(status().isCreated());
        postJson("/api/v1/policies", policyJson(s, cid))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("DUPLICATE_SUBMISSION"))
                .andExpect(jsonPath("$.retryable").value(false))
                .andExpect(jsonPath("$.context.policyId").isNumber());
    }

    @Test
    void validationErrorsListEveryField() throws Exception {
        postJson("/api/v1/policies", "{\"submissionId\":\"bad id!\",\"customerId\":1,"
                + "\"effectiveDate\":\"2026-07-01\",\"expirationDate\":\"2026-01-01\","
                + "\"totalInsuredValue\":-5,\"appetiteDecision\":\"ACCEPT\"}")
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"))
                .andExpect(jsonPath("$.violations[*].field", hasItem("submissionId")))
                .andExpect(jsonPath("$.violations[*].field", hasItem("totalInsuredValue")))
                .andExpect(jsonPath("$.violations[*].field", hasItem("dateRangeValid")));
    }

    @Test
    void malformedEnumIsMalformedRequest() throws Exception {
        long cid = createCustomer("Enum Test Co", fein());
        postJson("/api/v1/policies", policyJson(sub(), cid).replace("ACCEPT", "MAYBE"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("MALFORMED_REQUEST"));
    }

    @Test
    void unknownCustomerIs404() throws Exception {
        postJson("/api/v1/policies", policyJson(sub(), 999_999))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("CUSTOMER_NOT_FOUND"));
    }

    @Test
    void illegalTransitionIsRejected() throws Exception {
        long cid = createCustomer("Transition Co", fein());
        String body = postJson("/api/v1/policies", policyJson(sub(), cid)).andReturn().getResponse()
                .getContentAsString();
        long pid = mapper.readTree(body).get("id").asLong();
        mvc.perform(patch("/api/v1/policies/" + pid + "/status").contentType(MediaType.APPLICATION_JSON)
                .content("{\"status\":\"DECLINED\"}")).andExpect(status().isOk());
        mvc.perform(patch("/api/v1/policies/" + pid + "/status").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"APPROVED\"}"))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("INVALID_STATUS_TRANSITION"))
                .andExpect(jsonPath("$.context.currentStatus").value("DECLINED"));
        // Same status again is an idempotent no-op.
        mvc.perform(patch("/api/v1/policies/" + pid + "/status").contentType(MediaType.APPLICATION_JSON)
                .content("{\"status\":\"DECLINED\"}")).andExpect(status().isOk());
    }

    @Test
    void customerLookupByFeinAndNormalizedName() throws Exception {
        String f = fein();
        long cid = createCustomer("Gulf Coast Cold Storage, Inc.", f);
        mvc.perform(get("/api/v1/customers/lookup").param("fein", f.substring(0, 2) + "-" + f.substring(2)))
                .andExpect(status().isOk()).andExpect(jsonPath("$[0].id").value(cid));
        mvc.perform(get("/api/v1/customers/lookup").param("name", "GULF COAST COLD STORAGE INC"))
                .andExpect(status().isOk()).andExpect(jsonPath("$[0].id").value(cid));
        mvc.perform(get("/api/v1/customers/lookup").param("name", "Nobody Here LLC"))
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("CUSTOMER_NOT_FOUND"));
        postJson("/api/v1/customers", "{\"name\":\"Other\",\"fein\":\"" + f + "\"}")
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("DUPLICATE_CUSTOMER"));
    }

    @Test
    void reviewTaskIsIdempotentPerSubmission() throws Exception {
        String s = sub();
        String req = "{\"submissionId\":\"" + s + "\",\"reasons\":[\"conflict: insured.fein\"],\"priority\":\"HIGH\"}";
        JsonNode a = mapper.readTree(postJson("/api/v1/review-tasks", req).andExpect(status().isCreated())
                .andReturn().getResponse().getContentAsString());
        JsonNode b = mapper.readTree(postJson("/api/v1/review-tasks", req).andExpect(status().isCreated())
                .andReturn().getResponse().getContentAsString());
        org.junit.jupiter.api.Assertions.assertEquals(a.get("id"), b.get("id"));
        mvc.perform(get("/api/v1/review-tasks").param("submissionId", s))
                .andExpect(jsonPath("$", hasSize(1)))
                .andExpect(jsonPath("$[0].reasons[0]").value("conflict: insured.fein"));
        postJson("/api/v1/review-tasks", "{\"submissionId\":\"" + s + "\",\"reasons\":[]}")
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("VALIDATION_FAILED"));
    }

    @Test
    void faultInjectionFailsThenSucceeds() throws Exception {
        String key = UUID.randomUUID().toString();
        for (int i = 0; i < 2; i++) {
            mvc.perform(post("/api/v1/customers").contentType(MediaType.APPLICATION_JSON)
                            .header("X-Fault-Inject", "2").header("Idempotency-Key", key)
                            .content("{\"name\":\"Flaky Co\"}"))
                    .andExpect(status().isServiceUnavailable())
                    .andExpect(header().string("Retry-After", "0"))
                    .andExpect(jsonPath("$.code").value("SERVICE_UNAVAILABLE"))
                    .andExpect(jsonPath("$.retryable").value(true));
        }
        mvc.perform(post("/api/v1/customers").contentType(MediaType.APPLICATION_JSON)
                        .header("X-Fault-Inject", "2").header("Idempotency-Key", key)
                        .content("{\"name\":\"Flaky Co\"}"))
                .andExpect(status().isCreated());
    }
}
