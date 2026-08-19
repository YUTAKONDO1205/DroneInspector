function run_iqa()
%RUN_IQA Execute MATLAB R2024a's standard NR-IQA metrics on real imagery.
%
% Reads the commit-pinned manifest produced by tools/download_datasets.py,
% applies the same nine degradations as the Python experiment, and writes one
% observation-level CSV plus a site-disjoint TACK summary. Raw images remain in
% the local ignored data directory and are never copied into the paper package.

scriptDir = fileparts(mfilename("fullpath"));
extRoot = fileparts(scriptDir);
root = fileparts(extRoot);
resultsDir = fullfile(extRoot, "results");
logsDir = fullfile(extRoot, "logs");
if ~isfolder(resultsDir), mkdir(resultsDir); end
if ~isfolder(logsDir), mkdir(logsDir); end
logPath = fullfile(logsDir, "matlab_iqa.log");
diary off
if isfile(logPath), delete(logPath); end
diary(logPath); cleanup = onCleanup(@() diary("off")); %#ok<NASGU>

fprintf("run_iqa start %s\n", string(datetime("now", "Format", "yyyy-MM-dd HH:mm:ss Z")));
fprintf("MATLAB %s\n", version);
required = ["Image Processing Toolbox", "Statistics and Machine Learning Toolbox"];
vInstalled = ver;
installed = string({vInstalled.Name});
for name = required
    fprintf("toolbox %-45s installed=%d\n", name, any(installed == name));
end
assert(any(installed == "Image Processing Toolbox"), "Image Processing Toolbox is required.");

manifestPath = fullfile(resultsDir, "data_manifest.csv");
assert(isfile(manifestPath), "Run tools/download_datasets.py first: %s", manifestPath);
M = readtable(manifestPath, "TextType", "string");
M = M(M.kind == "image", :);
assert(sum(M.dataset == "tack") == 156, "Expected 156 TACK images.");
assert(sum(M.dataset == "sewer_pipe") >= 1, "No sewer-pipe sample found.");

cal = jsondecode(fileread(fullfile(root, "_analysis_and_design", "results", ...
    "quality_calibration.json")));
ref = cal.normalization_reference;

conditions = ["clean", "gauss_blur_k5", "gauss_blur_k9", "gauss_blur_k15", ...
    "motion_blur_15", "motion_blur_25", "underexpose_0.35", ...
    "overexpose_2.2", "lowcontrast_0.30"];
nRows = height(M) * numel(conditions);

dataset = strings(nRows,1); file = strings(nRows,1); split = strings(nRows,1);
groupId = strings(nRows,1); label = strings(nRows,1); target = nan(nRows,1);
classIds = strings(nRows,1); condition = strings(nRows,1);
qImage = nan(nRows,1); sharpness = nan(nRows,1); contrast = nan(nRows,1);
exposure = nan(nRows,1); piqeScore = nan(nRows,1); brisqueScore = nan(nRows,1);
niqeScore = nan(nRows,1);

k = 0;
for i = 1:height(M)
    local = fullfile(extRoot, strrep(M.local_path(i), "/", filesep));
    I = imread(local);
    if size(I,3) == 1, I = repmat(I, 1, 1, 3); end
    if ~isa(I, "uint8"), I = im2uint8(I); end
    for c = 1:numel(conditions)
        k = k + 1;
        J = applyDegradation(I, conditions(c));
        [q, f] = qualityFromImage(J, ref);
        dataset(k) = M.dataset(i); file(k) = M.repo_path(i); split(k) = M.split(i);
        groupId(k) = M.group_id(i); label(k) = M.label(i);
        target(k) = numericOrNaN(M.target(i)); classIds(k) = M.class_ids(i);
        condition(k) = conditions(c); qImage(k) = q;
        sharpness(k) = f.sharpness; contrast(k) = f.contrast; exposure(k) = f.exposure;
        % These are the MathWorks implementations, not local approximations.
        piqeScore(k) = piqe(J);
        brisqueScore(k) = brisque(J);
        niqeScore(k) = niqe(J);
    end
    if mod(i,25) == 0 || i == height(M)
        fprintf("processed image %d/%d (%d observations)\n", i, height(M), k);
    end
end

T = table(dataset,file,split,groupId,label,target,classIds,condition,qImage, ...
    sharpness,contrast,exposure,piqeScore,brisqueScore,niqeScore);
outCsv = fullfile(resultsDir, "matlab_iqa_observations.csv");
writetable(T, outCsv);

summary = summarizeResults(T);
summary.matlab_version = version;
summary.release = version("-release");
v = ver;
summary.toolboxes = struct("name", {v.Name}, "version", {v.Version});
summary.source_manifest = manifestPath;
summary.observation_rows = height(T);
summary.metric_implementations = struct( ...
    "piqe", "MathWorks Image Processing Toolbox piqe", ...
    "brisque", "MathWorks Image Processing Toolbox brisque", ...
    "niqe", "MathWorks Image Processing Toolbox niqe");
summary.calibration_warning = [ ...
    "TACK thresholds use TA+TB synthetic-degradation labels and a 6.2% clean budget; " ...
    "TC is held out by tunnel. This is site-disjoint threshold transfer, not natural-degradation validation."];
summary.threshold_serialization_policy = [ ...
    "All threshold comparisons are strict. A selected q_image threshold within 16 ulp " ...
    "of the analytic three-factor floor candidate 1e-3 is serialized as literal 0.001; " ...
    "an assertion verifies that canonicalization does not change any in-memory decision."];
jsonPath = fullfile(resultsDir, "matlab_iqa_summary.json");
fid = fopen(jsonPath, "w", "n", "UTF-8");
assert(fid >= 0, "Could not open %s", jsonPath);
fprintf(fid, "%s\n", jsonencode(summary, PrettyPrint=true)); fclose(fid);

fprintf("wrote %s (%d rows)\n", outCsv, height(T));
fprintf("wrote %s\n", jsonPath);
fprintf("run_iqa complete %s\n", string(datetime("now", "Format", "yyyy-MM-dd HH:mm:ss Z")));
end

function J = applyDegradation(I, name)
switch name
    case "clean"
        J = I;
    case {"gauss_blur_k5", "gauss_blur_k9", "gauss_blur_k15"}
        kernel = sscanf(char(name), "gauss_blur_k%d");
        sigma = 0.3 * ((kernel - 1) * 0.5 - 1) + 0.8; % OpenCV sigma=0 rule
        J = imgaussfilt(I, sigma, FilterSize=kernel, Padding="symmetric");
    case {"motion_blur_15", "motion_blur_25"}
        kernel = sscanf(char(name), "motion_blur_%d");
        h = zeros(kernel, kernel); h(floor(kernel/2)+1,:) = 1/kernel;
        J = imfilter(I, h, "symmetric", "same", "corr");
    case "underexpose_0.35"
        J = uint8(floor(min(255, max(0, double(I) * 0.35))));
    case "overexpose_2.2"
        J = uint8(floor(min(255, max(0, double(I) * 2.2))));
    case "lowcontrast_0.30"
        mu = mean(double(I), "all");
        J = uint8(floor(min(255, max(0, (double(I) - mu) * 0.30 + mu))));
    otherwise
        error("Unknown degradation %s", name);
end
end

function [q, factors] = qualityFromImage(I, ref)
G = rgb2gray(I);
lap = imfilter(double(G), [0 1 0; 1 -4 1; 0 1 0], "symmetric", "same", "corr");
v = var(lap, 1, "all");
c = std(double(G(:)), 1) / 255;
clip = mean(G(:) <= 5 | G(:) >= 250);
s = min(1, v / ref.L_ref);
co = min(1, c / ref.C_ref);
e = max(0, 1 - clip / ref.T_clip);
epsFloor = 1e-9;
factors = struct("sharpness", max(s,epsFloor), ...
    "contrast", max(co,epsFloor), "exposure", max(e,epsFloor));
q = (factors.sharpness * factors.contrast * factors.exposure)^(1/3);
end

function x = numericOrNaN(value)
if isnumeric(value)
    x = double(value);
    if isempty(x), x = NaN; end
else
    x = str2double(value);
    if ismissing(value) || strlength(value) == 0, x = NaN; end
end
end

function summary = summarizeResults(T)
summary = struct;
summary.datasets = struct;
for d = ["tack", "sewer_pipe"]
    S = T(T.dataset == d,:);
    entry = struct;
    entry.images = numel(unique(S.file));
    entry.observations = height(S);
    entry.q_below_0_98_pct = 100 * mean(S.qImage < 0.98);
    conds = unique(S.condition, "stable");
    rows = repmat(struct, numel(conds), 1);
    for j = 1:numel(conds)
        C = S(S.condition == conds(j),:);
        rows(j).condition = char(conds(j));
        rows(j).n = height(C);
        rows(j).q_median = median(C.qImage);
        rows(j).q_reject_0_98_pct = 100 * mean(C.qImage < 0.98);
        rows(j).piqe_median = median(C.piqeScore);
        rows(j).brisque_median = median(C.brisqueScore);
        rows(j).niqe_median = median(C.niqeScore);
    end
    entry.by_condition = rows;
    summary.datasets.(char(d)) = entry;
end

% Site-disjoint calibration: TA+TB threshold selection, TC test.
tack = T(T.dataset == "tack",:);
cal = tack(tack.split == "TA" | tack.split == "TB",:);
test = tack(tack.split == "TC",:);
metrics = ["qImage", "piqeScore", "brisqueScore", "niqeScore"];
site = struct;
for metric = metrics
    lowerIsWorse = metric == "qImage";
    rawThreshold = selectThreshold(cal, metric, lowerIsWorse, 0.062);
    threshold = canonicalizeThreshold([cal.(metric);test.(metric)], ...
        metric,rawThreshold,lowerIsWorse);
    site.(char(metric)) = evaluateThreshold(test, metric, threshold, lowerIsWorse);
    site.(char(metric)).raw_selected_threshold = rawThreshold;
    site.(char(metric)).comparison = strictComparison(lowerIsWorse);
end
summary.tack_site_disjoint = struct("calibration_tunnels", "TA+TB", ...
    "test_tunnel", "TC", "clean_budget", 0.062, "metrics", site);
end

function threshold=canonicalizeThreshold(values,metric,rawThreshold,lowerIsWorse)
threshold=rawThreshold;
if metric=="qImage" && abs(rawThreshold-1e-3)<=16*eps(1e-3)
    threshold=1e-3;
end
if lowerIsWorse
    rawFlag=values<rawThreshold; canonicalFlag=values<threshold;
else
    rawFlag=values>rawThreshold; canonicalFlag=values>threshold;
end
assert(isequal(rawFlag,canonicalFlag), ...
    "Threshold canonicalization changed an in-memory calibration decision.");
end

function text=strictComparison(lowerIsWorse)
if lowerIsWorse
    text="strict value < threshold";
else
    text="strict value > threshold";
end
end

function threshold = selectThreshold(cal, metric, lowerIsWorse, alpha)
x = cal.(metric); clean = cal.condition == "clean"; degraded = ~clean;
grid = unique(x);
bestCaught = -1; threshold = NaN; bestCost = inf;
for t = reshape(grid,1,[])
    if lowerIsWorse, flag = x < t; else, flag = x > t; end
    cleanCost = mean(flag(clean));
    caught = mean(flag(degraded));
    if cleanCost <= alpha + 1e-12 && ...
            (caught > bestCaught || (caught == bestCaught && cleanCost < bestCost))
        threshold = t; bestCaught = caught; bestCost = cleanCost;
    end
end
end

function out = evaluateThreshold(test, metric, threshold, lowerIsWorse)
x = test.(metric);
if lowerIsWorse, flag = x < threshold; else, flag = x > threshold; end
clean = test.condition == "clean"; degraded = ~clean;
out = struct("threshold", threshold, ...
    "test_clean_reject_pct", 100*mean(flag(clean)), ...
    "test_degraded_reject_pct", 100*mean(flag(degraded)), ...
    "test_n_clean", sum(clean), "test_n_degraded", sum(degraded));
end
