function decision = monitorDecision(score, delta, marginMin, qImage, qMin, legacyTau)
%MONITORDECISION Classify around delta and expose two distinct monitors.
%   The primary output monitor is the decision margin abs(score-delta).
%   The legacy monitor is deliberately fixed at the 0.5 boundary:
%       legacyConfidence = max(score, 1-score).
%   It is reported separately and is aligned with the classifier only when
%   delta == 0.5.  It is never generalized to max(score-delta, ...).

arguments
    score {mustBeNumeric, mustBeReal}
    delta (1,1) double {mustBeGreaterThanOrEqual(delta, 0), mustBeLessThanOrEqual(delta, 1)}
    marginMin (1,1) double {mustBeGreaterThanOrEqual(marginMin, 0), mustBeLessThanOrEqual(marginMin, 1)}
    qImage {mustBeNumeric, mustBeReal} = 1
    qMin (1,1) double {mustBeGreaterThanOrEqual(qMin, 0), mustBeLessThanOrEqual(qMin, 1)} = 0.98
    legacyTau (1,1) double {mustBeGreaterThanOrEqual(legacyTau, 0.5), mustBeLessThanOrEqual(legacyTau, 1)} = 0.998244
end

if any(~isfinite(score(:))) || any(score(:) < 0 | score(:) > 1)
    error("isr:monitorDecision:InvalidScore", "score must be finite and in [0,1].");
end
if any(~isfinite(qImage(:))) || any(qImage(:) < 0 | qImage(:) > 1)
    error("isr:monitorDecision:InvalidQuality", "qImage must be finite and in [0,1].");
end

score = double(score);
qImage = double(qImage);
try
    qualityReject = qImage < qMin;
    decisionMargin = abs(score - delta);
    marginReject = decisionMargin < marginMin;
catch ME
    error("isr:monitorDecision:SizeMismatch", ...
        "score and qImage must have compatible sizes: %s", ME.message);
end

legacyConfidence = max(score, 1 - score);
legacyReject = legacyConfidence < legacyTau;
legacyApplicable = abs(delta - 0.5) <= 8 * eps(0.5);

decision = struct( ...
    "delta", delta, ...
    "classPositive", score >= delta, ...
    "decisionMargin", decisionMargin, ...
    "marginMin", marginMin, ...
    "marginReject", marginReject, ...
    "qualityReject", qualityReject, ...
    "fusedReject", qualityReject | marginReject, ...
    "legacyConfidence", legacyConfidence, ...
    "legacyTau", legacyTau, ...
    "legacyReject", legacyReject, ...
    "legacyApplicable", legacyApplicable, ...
    "legacyAlignedReject", legacyReject & legacyApplicable);
end
