function [qImage, factors] = qualityScore(lapVar, rmsContrast, clipFraction, reference, floorEps)
%QUALITYSCORE Reproduce the three-factor q_image definition used by the paper.
%   q = (sharpness * contrast * exposure)^(1/3), where every factor is
%   bounded to [floorEps, 1].  The reference struct accepts either the
%   MATLAB-facing names VRef/CRef/TClip or the JSON names L_ref/C_ref/T_clip.

arguments
    lapVar {mustBeNumeric, mustBeReal}
    rmsContrast {mustBeNumeric, mustBeReal}
    clipFraction {mustBeNumeric, mustBeReal}
    reference (1,1) struct
    floorEps (1,1) double {mustBePositive, mustBeLessThanOrEqual(floorEps, 1)} = 1e-9
end

mustBeFiniteNonnegative(lapVar, "lapVar");
mustBeFiniteNonnegative(rmsContrast, "rmsContrast");
mustBeFiniteNonnegative(clipFraction, "clipFraction");

vRef = referenceValue(reference, ["VRef", "L_ref"]);
cRef = referenceValue(reference, ["CRef", "C_ref"]);
tClip = referenceValue(reference, ["TClip", "T_clip"]);

try
    sharpRaw = min(1, double(lapVar) ./ vRef);
    contrastRaw = min(1, double(rmsContrast) ./ cRef);
    exposureRaw = max(0, 1 - double(clipFraction) ./ tClip);
catch ME
    error("isr:qualityScore:SizeMismatch", ...
        "lapVar, rmsContrast and clipFraction must have compatible sizes: %s", ME.message);
end

sharpness = max(sharpRaw, floorEps);
contrast = max(contrastRaw, floorEps);
exposure = max(exposureRaw, floorEps);
qImage = (sharpness .* contrast .* exposure) .^ (1/3);

factors = struct( ...
    "sharpness", sharpness, ...
    "contrast", contrast, ...
    "exposure", exposure, ...
    "sharpnessRaw", sharpRaw, ...
    "contrastRaw", contrastRaw, ...
    "exposureRaw", exposureRaw, ...
    "VRef", vRef, ...
    "CRef", cRef, ...
    "TClip", tClip, ...
    "floorEps", floorEps);
end

function value = referenceValue(reference, candidates)
for name = candidates
    if isfield(reference, name)
        value = double(reference.(name));
        validateattributes(value, {'double'}, {'scalar', 'real', 'finite', 'positive'});
        return
    end
end
error("isr:qualityScore:MissingReference", ...
    "Reference must contain one of: %s", strjoin(candidates, ", "));
end

function mustBeFiniteNonnegative(value, name)
if any(~isfinite(value(:))) || any(value(:) < 0)
    error("isr:qualityScore:InvalidInput", "%s must be finite and nonnegative.", name);
end
end
