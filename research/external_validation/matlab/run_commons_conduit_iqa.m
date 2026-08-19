function run_commons_conduit_iqa()
%RUN_COMMONS_CONDUIT_IQA Standard-IQA pass over the licensed conduit-interior probe.
%
% Reads the SAME crop PNGs the Python probe wrote, so the two languages see
% byte-identical pixels and the q comparison is a genuine cross-language check
% rather than two independent re-derivations of a region of interest.
%
% Applies the nine frozen conditions and MathWorks piqe/brisque/niqe, plus the
% package's own q.  Descriptive only: this set carries no crack labels and no
% accuracy, prevalence or transfer claim is made or implied.

scriptDir = fileparts(mfilename("fullpath"));
extRoot = fileparts(scriptDir);
root = fileparts(extRoot);
resultsDir = fullfile(extRoot, "results");
cropDir = fullfile(extRoot, "data", "commons_crops");
logsDir = fullfile(extRoot, "logs");
if ~isfolder(resultsDir), mkdir(resultsDir); end
if ~isfolder(logsDir), mkdir(logsDir); end
logPath = fullfile(logsDir, "commons_conduit_matlab_iqa.log");
diary off
if isfile(logPath), delete(logPath); end
diary(logPath);
cleanup = onCleanup(@() diary("off")); %#ok<NASGU>

fprintf("commons conduit IQA start %s\n", string(datetime("now","Format","yyyy-MM-dd HH:mm:ss Z")));
fprintf("MATLAB %s\n", version);
assert(license("test","image_toolbox"), "Image Processing Toolbox is required.");

summaryPath = fullfile(resultsDir, "commons_conduit_summary.json");
assert(isfile(summaryPath), "Run the Python probe first: %s", summaryPath);
probe = jsondecode(fileread(summaryPath));
expectedImages = probe.counts.base_images;

listing = dir(fullfile(cropDir, "crop_*.png"));
assert(numel(listing) == expectedImages, ...
    "Expected %d crops, found %d.", expectedImages, numel(listing));
[~, order] = sort(string({listing.name}));
listing = listing(order);

cal = jsondecode(fileread(fullfile(root, "_analysis_and_design", "results", ...
    "quality_calibration.json")));
ref = cal.normalization_reference;
qMin = cal.q_min;

conditions = ["clean", "gauss_blur_k5", "gauss_blur_k9", "gauss_blur_k15", ...
    "motion_blur_15", "motion_blur_25", "underexpose_0.35", ...
    "overexpose_2.2", "lowcontrast_0.30"];
nRows = numel(listing) * numel(conditions);

cropFile = strings(nRows,1); stratum = strings(nRows,1); condition = strings(nRows,1);
qImage = nan(nRows,1); qImage227 = nan(nRows,1);
sharpness = nan(nRows,1); contrast = nan(nRows,1); exposure = nan(nRows,1);
piqeScore = nan(nRows,1); brisqueScore = nan(nRows,1); niqeScore = nan(nRows,1);

k = 0;
for i = 1:numel(listing)
    name = string(listing(i).name);
    I = imread(fullfile(cropDir, name));
    if size(I,3) == 1, I = repmat(I,1,1,3); end
    if ~isa(I,"uint8"), I = im2uint8(I); end
    % crop_NN_<stratum>.png
    parts = split(erase(name, ".png"), "_");
    strat = join(parts(3:end), "_");
    for c = 1:numel(conditions)
        k = k + 1;
        J = applyDegradation(I, conditions(c));
        [q, factors] = qualityFromImage(J, ref);
        G = rgb2gray(J);
        G227 = imresize(G, [227 227], "box");   % area-average, matches cv2.INTER_AREA
        q227 = qualityFromGray(G227, ref);
        cropFile(k) = name; stratum(k) = strat; condition(k) = conditions(c);
        qImage(k) = q; qImage227(k) = q227;
        sharpness(k) = factors.sharpness; contrast(k) = factors.contrast;
        exposure(k) = factors.exposure;
        piqeScore(k) = piqe(J);
        brisqueScore(k) = brisque(J);
        niqeScore(k) = niqe(J);
    end
end

T = table(cropFile, stratum, condition, qImage, qImage227, sharpness, contrast, ...
    exposure, piqeScore, brisqueScore, niqeScore, ...
    'VariableNames', {'crop_file','stratum','condition','q_image','q_image_227', ...
    'sharpness_factor','contrast_factor','exposure_factor','piqe','brisque','niqe'});
csvPath = fullfile(resultsDir, "commons_conduit_matlab_iqa_observations.csv");
writetable(T, csvPath);

clean = T(T.condition == "clean", :);
degraded = T(T.condition ~= "clean", :);

summary = struct;
summary.status = "complete";
summary.scope = "standard-IQA pass over licensed conduit-interior crops";
summary.accuracy_claimed = false;
summary.dataset_level_validation_claimed = false;
summary.thresholds_retuned = false;
summary.reads_same_pixels_as_python_probe = true;
summary.counts = struct("images", numel(listing), "conditions", numel(conditions), ...
    "observation_rows", height(T));
summary.q_min = qMin;
summary.clean = struct( ...
    "n", height(clean), ...
    "q_median", median(clean.q_image), ...
    "q_227_median", median(clean.q_image_227), ...
    "q_reject_count", sum(clean.q_image < qMin), ...
    "piqe_median", median(clean.piqe), ...
    "brisque_median", median(clean.brisque), ...
    "niqe_median", median(clean.niqe));
summary.degraded = struct( ...
    "n", height(degraded), ...
    "q_median", median(degraded.q_image), ...
    "q_reject_count", sum(degraded.q_image < qMin), ...
    "piqe_median", median(degraded.piqe), ...
    "brisque_median", median(degraded.brisque), ...
    "niqe_median", median(degraded.niqe));

rows = repmat(struct, numel(conditions), 1);
for c = 1:numel(conditions)
    C = T(T.condition == conditions(c), :);
    rows(c).condition = char(conditions(c));
    rows(c).n = height(C);
    rows(c).q_median = median(C.q_image);
    rows(c).q_227_median = median(C.q_image_227);
    rows(c).q_reject_count = sum(C.q_image < qMin);
    rows(c).q_227_reject_count = sum(C.q_image_227 < qMin);
    rows(c).piqe_median = median(C.piqe);
    rows(c).brisque_median = median(C.brisque);
    rows(c).niqe_median = median(C.niqe);
end
summary.by_condition = rows;

strataNames = unique(T.stratum);
srows = repmat(struct, numel(strataNames), 1);
for s = 1:numel(strataNames)
    C = clean(clean.stratum == strataNames(s), :);
    srows(s).stratum = char(strataNames(s));
    srows(s).n_clean = height(C);
    srows(s).q_median = median(C.q_image);
    srows(s).piqe_median = median(C.piqe);
    srows(s).brisque_median = median(C.brisque);
    srows(s).niqe_median = median(C.niqe);
end
summary.by_stratum_clean = srows;

summary.matlab_version = version;
summary.release = version("-release");
summary.metric_implementations = struct( ...
    "piqe", "MathWorks Image Processing Toolbox piqe", ...
    "brisque", "MathWorks Image Processing Toolbox brisque", ...
    "niqe", "MathWorks Image Processing Toolbox niqe");
summary.limitations = [ ...
    "Sixteen of seventeen images are archival monochrome film scans; their grain and tonal response are not those of a modern inspection camera."; ...
    "The set carries no crack labels, so no accuracy or transfer performance is computed."; ...
    "The independent unit is the base image (n=17); nine conditions multiply observations, not units."; ...
    "BRISQUE and NIQE ship with models fitted to natural photographic imagery and are used here without retraining."];

jsonPath = fullfile(resultsDir, "commons_conduit_matlab_iqa_summary.json");
fid = fopen(jsonPath, "w", "n", "UTF-8");
assert(fid >= 0, "Could not open %s", jsonPath);
fprintf(fid, "%s\n", jsonencode(summary, PrettyPrint=true)); fclose(fid);
fprintf("wrote %s (%d rows)\n", csvPath, height(T));
fprintf("wrote %s\n", jsonPath);
fprintf("commons conduit IQA complete %s\n", string(datetime("now","Format","yyyy-MM-dd HH:mm:ss Z")));
end

function J = applyDegradation(I, name)
switch name
    case "clean"
        J = I;
    case {"gauss_blur_k5", "gauss_blur_k9", "gauss_blur_k15"}
        kernel = sscanf(char(name), "gauss_blur_k%d");
        sigma = 0.3 * ((kernel - 1) * 0.5 - 1) + 0.8;
        J = imgaussfilt(I, sigma, FilterSize=kernel, Padding="symmetric");
    case {"motion_blur_15", "motion_blur_25"}
        kernel = sscanf(char(name), "motion_blur_%d");
        h = zeros(kernel,kernel); h(floor(kernel/2)+1,:) = 1/kernel;
        J = imfilter(I,h,"symmetric","same","corr");
    case "underexpose_0.35"
        J = uint8(floor(min(255,max(0,double(I)*0.35))));
    case "overexpose_2.2"
        J = uint8(floor(min(255,max(0,double(I)*2.2))));
    case "lowcontrast_0.30"
        mu = mean(double(I),"all");
        J = uint8(floor(min(255,max(0,(double(I)-mu)*0.30+mu))));
    otherwise
        error("Unknown degradation %s", name);
end
end

function [q, factors] = qualityFromImage(I, ref)
G = rgb2gray(I);
[q, factors] = qFactors(G, ref);
end

function q = qualityFromGray(G, ref)
q = qFactors(G, ref);
end

function [q, factors] = qFactors(G, ref)
lap = imfilter(double(G), [0 1 0;1 -4 1;0 1 0], "symmetric", "same", "corr");
v = var(lap,1,"all");
c = std(double(G(:)),1)/255;
clip = mean(G(:)<=5 | G(:)>=250);
s = min(1,v/ref.L_ref); co = min(1,c/ref.C_ref); e = max(0,1-clip/ref.T_clip);
epsFloor = 1e-9;
factors = struct("sharpness",max(s,epsFloor),"contrast",max(co,epsFloor), ...
    "exposure",max(e,epsFloor));
q = (factors.sharpness*factors.contrast*factors.exposure)^(1/3);
end
