function run_water_supply_iqa()
%RUN_WATER_SUPPLY_IQA Standard-IQA sanity probe on three published panels.
% The panels are CC BY 4.0 crops of Wang et al., Water 2025, Fig. 2,
% DOI 10.3390/w17182781.  This n=3 literature-figure probe is descriptive;
% it is not dataset-level validation or an accuracy experiment.

scriptDir = fileparts(mfilename("fullpath"));
extRoot = fileparts(scriptDir);
root = fileparts(extRoot);
resultsDir = fullfile(extRoot, "results");
dataDir = fullfile(extRoot, "data", "water_supply_mdpi");
logsDir = fullfile(extRoot, "logs");
if ~isfolder(resultsDir), mkdir(resultsDir); end
if ~isfolder(logsDir), mkdir(logsDir); end
logPath=fullfile(logsDir,"water_supply_matlab_iqa.log");
diary off
if isfile(logPath), delete(logPath); end
diary(logPath);
cleanup = onCleanup(@() diary("off")); %#ok<NASGU>

fprintf("water-supply figure IQA start %s\n", string(datetime("now", "Format", "yyyy-MM-dd HH:mm:ss Z")));
fprintf("MATLAB %s\n", version);
assert(license("test", "image_toolbox"), "Image Processing Toolbox is required.");

panel = ["corrosion"; "tuberculation"; "foreign_matter"];
file = ["panel_corrosion.png"; "panel_tuberculation.png"; "panel_foreign_matter.png"];
for i = 1:numel(file)
    assert(isfile(fullfile(dataDir, file(i))), "Missing panel %s; run Python probe first.", file(i));
    info=imfinfo(fullfile(dataDir,file(i)));
    assert(info.Height==460,"Expected y=220:680 central ROI height for %s",file(i));
end
manifestPath=fullfile(resultsDir,"water_supply_figure_manifest.csv");
manifest=readtable(manifestPath,"TextType","string");
derived=manifest(manifest.kind=="derived_crop",:);
assert(height(derived)==3 && all(derived.crop_top==220) && all(derived.crop_bottom==680), ...
    "Water-panel manifest does not describe the required y=220:680 crop.");

cal = jsondecode(fileread(fullfile(root, "_analysis_and_design", "results", ...
    "quality_calibration.json")));
ref = cal.normalization_reference;
conditions = ["clean", "gauss_blur_k5", "gauss_blur_k9", "gauss_blur_k15", ...
    "motion_blur_15", "motion_blur_25", "underexpose_0.35", ...
    "overexpose_2.2", "lowcontrast_0.30"];
nRows = numel(file) * numel(conditions);

outPanel = strings(nRows,1); outFile = strings(nRows,1); condition = strings(nRows,1);
qImage = nan(nRows,1); sharpness = nan(nRows,1); contrast = nan(nRows,1);
exposure = nan(nRows,1); piqeScore = nan(nRows,1); brisqueScore = nan(nRows,1);
niqeScore = nan(nRows,1);

k = 0;
for i = 1:numel(file)
    I = imread(fullfile(dataDir, file(i)));
    if size(I,3) == 1, I = repmat(I,1,1,3); end
    if ~isa(I,"uint8"), I = im2uint8(I); end
    for c = 1:numel(conditions)
        k = k + 1;
        J = applyDegradation(I, conditions(c));
        [q, factors] = qualityFromImage(J, ref);
        outPanel(k) = panel(i); outFile(k) = file(i); condition(k) = conditions(c);
        qImage(k) = q; sharpness(k) = factors.sharpness;
        contrast(k) = factors.contrast; exposure(k) = factors.exposure;
        piqeScore(k) = piqe(J);
        brisqueScore(k) = brisque(J);
        niqeScore(k) = niqe(J);
    end
end

T = table(outPanel,outFile,condition,qImage,sharpness,contrast,exposure, ...
    piqeScore,brisqueScore,niqeScore, ...
    'VariableNames', {'panel','file','condition','q_image','sharpness_factor', ...
    'contrast_factor','exposure_factor','piqe','brisque','niqe'});
csvPath = fullfile(resultsDir, "water_supply_matlab_iqa_observations.csv");
writetable(T, csvPath);

clean = T(T.condition == "clean",:);
summary = struct;
summary.status = "complete";
summary.scope = "three-panel published-figure standard-IQA sanity probe";
summary.accuracy_claimed = false;
summary.dataset_level_validation_claimed = false;
summary.source = struct( ...
    "doi", "10.3390/w17182781", ...
    "figure", 2, ...
    "license", "CC BY 4.0", ...
    "manifest", "results/water_supply_figure_manifest.csv", ...
    "crop_policy", "uniform central ROI y=220:680; privacy/metadata bands excluded before all inference and IQA", ...
    "full_corpus_availability", "available on request from article authors; not used here");
summary.counts = struct("panels", numel(file), "conditions", numel(conditions), ...
    "observation_rows", height(T));
summary.clean = struct( ...
    "q", clean.q_image', "piqe", clean.piqe', "brisque", clean.brisque', "niqe", clean.niqe', ...
    "q_median", median(clean.q_image), "piqe_median", median(clean.piqe), ...
    "brisque_median", median(clean.brisque), "niqe_median", median(clean.niqe));

rows = repmat(struct, numel(conditions), 1);
for c = 1:numel(conditions)
    C = T(T.condition == conditions(c),:);
    rows(c).condition = char(conditions(c));
    rows(c).n = height(C);
    rows(c).q_median = median(C.q_image);
    rows(c).q_reject_0_98_pct = 100*mean(C.q_image < 0.98);
    rows(c).piqe_median = median(C.piqe);
    rows(c).brisque_median = median(C.brisque);
    rows(c).niqe_median = median(C.niqe);
end
summary.by_condition = rows;
summary.matlab_version = version;
summary.release = version("-release");
summary.metric_implementations = struct( ...
    "piqe", "MathWorks Image Processing Toolbox piqe", ...
    "brisque", "MathWorks Image Processing Toolbox brisque", ...
    "niqe", "MathWorks Image Processing Toolbox niqe");
summary.limitations = [ ...
    "Only three panels from a single published composite figure are used."; ...
    "Source-caption labels are not independently re-annotated."; ...
    "No accuracy, prevalence, calibration, or dataset-level transfer claim is made."];

jsonPath = fullfile(resultsDir, "water_supply_matlab_iqa_summary.json");
fid = fopen(jsonPath, "w", "n", "UTF-8");
assert(fid >= 0, "Could not open %s", jsonPath);
fprintf(fid, "%s\n", jsonencode(summary, PrettyPrint=true)); fclose(fid);
fprintf("wrote %s (%d rows)\n", csvPath, height(T));
fprintf("wrote %s\n", jsonPath);
fprintf("water-supply figure IQA complete %s\n", string(datetime("now", "Format", "yyyy-MM-dd HH:mm:ss Z")));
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
