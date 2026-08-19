function summary = runPerceptionSpeedSeedSweep(resultsDir, options)
%RUNPERCEPTIONSPEEDSEEDSWEEP Re-measure E4 over many random station orders.
%   E4's published result is a NEGATIVE one -- no perception-aware speed law
%   beats a constant slow sweep -- and it was measured on ONE corridor, the
%   1,000 stations permuted with seed 20260828.  A negative result measured on
%   one draw invites the obvious objection that the draw was lucky, so this
%   re-runs the whole 40-pair comparison over N further random corridors and
%   reports how often the ordering holds.
%
%   Two halves of the answer are structurally different and are reported
%   separately, because collapsing them would overstate what the sweep shows:
%
%     * The three FIXED_v controllers return v_max unconditionally
%       (runPerceptionSpeedMIL.m, the `ctl.mode ~= 0` branch), so their
%       elapsed time is a sum over the same 1,000 stations in a different
%       order.  They are PERMUTATION-INVARIANT by construction.  This sweep
%       measures that rather than assuming it: if any FIXED_* aggregate moves
%       with the seed, the invariance argument is wrong and the run says so.
%     * The seven perception-aware controllers carry speed across stations, so
%       their cost genuinely depends on the order.  The sweep puts a
%       distribution on those, and the question is whether the best of them
%       ever crosses the (constant) FIXED_0.30 baseline.
%
%   Everything runs through the same Simulink model and the same all-step
%   oracle assertion as the published run; only the station order changes.

arguments
    resultsDir (1,1) string = ""
    options.NumSeeds (1,1) double = 30
    options.MetaSeed (1,1) double = 20260911
    options.Stem (1,1) string = "perception_speed_permutation"
end

matlabDir = fileparts(mfilename("fullpath"));
if strlength(resultsDir) == 0
    resultsDir = fullfile(matlabDir, "results");
end
if ~isfolder(resultsDir), mkdir(resultsDir); end
addpath(matlabDir);

publishedSeed = 20260828;
metaStream = RandStream("mt19937ar", "Seed", options.MetaSeed);
drawn = randi(metaStream, [1, 2^31 - 2], 1, options.NumSeeds);
drawn = drawn(drawn ~= publishedSeed);
seeds = [publishedSeed, drawn];

% Build once; every seed after that reuses the loaded model.
modelPath = fullfile(matlabDir, "models", "perception_speed.slx");
buildPerceptionSpeedMIL(modelPath);
load_system(modelPath);
cleanup = onCleanup(@() closeQuiet("perception_speed")); %#ok<NASGU>

all = table();
totalRows = 0;
totalMismatches = 0;
wall = tic;
for i = 1:numel(seeds)
    t0 = tic;
    [s, rows] = runPerceptionSpeedMIL(resultsDir, Seed=seeds(i), ...
        Rebuild=false, Write=false);
    rows.seed = repmat(seeds(i), height(rows), 1);
    rows.seed_index = repmat(i - 1, height(rows), 1);
    all = [all; rows]; %#ok<AGROW>
    totalRows = totalRows + s.model_rows;
    totalMismatches = totalMismatches + s.oracle_mismatches;
    fprintf("[perm] %3d/%3d seed=%10d rows=%6d oracle=%d  %5.1f s (elapsed %5.1f s)\n", ...
        i, numel(seeds), seeds(i), s.model_rows, s.oracle_mismatches, ...
        toc(t0), toc(wall));
end

if totalMismatches ~= 0
    error("isr:runPerceptionSpeedSeedSweep:OracleMismatch", ...
        "%d model/oracle mismatches across %d rows.", totalMismatches, totalRows);
end

writetable(all, fullfile(resultsDir, options.Stem + ".csv"));

% ---- analysis -----------------------------------------------------------
summary = struct();
summary.schemaVersion = "1.0";
summary.generatedUtc = char(datetime("now", "TimeZone", "UTC", ...
    "Format", "yyyy-MM-dd'T'HH:mm:ss'Z'"));
summary.model = string(modelPath);
summary.model_sha256 = fileSha256Local(modelPath);
summary.published_seed = publishedSeed;
summary.meta_seed = options.MetaSeed;
summary.seeds = seeds;
summary.orders = numel(seeds);
summary.model_rows = totalRows;
summary.oracle_mismatches = totalMismatches;
summary.wall_seconds = toc(wall);

controllers = unique(all.controller, "stable");
configurations = unique(all.configuration, "stable");

% (1) Which controllers are permutation-invariant, measured rather than argued.
inv = struct([]);
for k = 1:numel(controllers)
    for c = 1:numel(configurations)
        sub = all(all.controller == controllers(k) & ...
                  all.configuration == configurations(c), :);
        entry = struct();
        entry.controller = controllers(k);
        entry.configuration = configurations(c);
        entry.n = height(sub);
        entry.elapsed_min = min(sub.elapsed_time);
        entry.elapsed_max = max(sub.elapsed_time);
        entry.elapsed_mean = mean(sub.elapsed_time);
        entry.elapsed_std = std(sub.elapsed_time);
        entry.elapsed_range = max(sub.elapsed_time) - min(sub.elapsed_time);
        entry.reobs_min = min(sub.reobservations);
        entry.reobs_max = max(sub.reobservations);
        entry.misses_min = min(sub.silent_misses);
        entry.misses_max = max(sub.silent_misses);
        % Exact equality is the wrong test here. elapsed_time is a sum of
        % 1/v terms and the order of that summation IS what the permutation
        % changes, so two constant-speed runs agree to rounding, not to the
        % bit: measured worst case 1.0e-11 station times over 31 orders.
        % Counts are integers and are compared exactly.
        entry.invariant = entry.elapsed_range < 1e-9 && ...
            entry.reobs_min == entry.reobs_max && ...
            entry.misses_min == entry.misses_max;
        if isempty(inv), inv = entry; else, inv(end+1) = entry; end %#ok<AGROW>
    end
end
summary.per_controller = inv;

% (2) The claim under test, per configuration and per seed: does the cheapest
%     perception-aware controller ever cost less than the constant slow sweep?
verdicts = struct([]);
for c = 1:numel(configurations)
    sub = all(all.configuration == configurations(c), :);
    baseRows = sub(sub.controller == "FIXED_0.30", :);
    paRows = sub(sub.mode ~= 0, :);
    seedsHere = unique(sub.seed, "stable");
    bestPa = zeros(numel(seedsHere), 1);
    bestPaName = strings(numel(seedsHere), 1);
    baseCost = zeros(numel(seedsHere), 1);
    for i = 1:numel(seedsHere)
        p = paRows(paRows.seed == seedsHere(i), :);
        [bestPa(i), j] = min(p.elapsed_time);
        bestPaName(i) = p.controller(j);
        baseCost(i) = baseRows.elapsed_time(baseRows.seed == seedsHere(i));
    end
    v = struct();
    v.configuration = configurations(c);
    v.baseline_controller = "FIXED_0.30";
    v.baseline_cost_min = min(baseCost);
    v.baseline_cost_max = max(baseCost);
    v.best_pa_cost_min = min(bestPa);
    v.best_pa_cost_max = max(bestPa);
    v.best_pa_cost_mean = mean(bestPa);
    v.best_pa_cost_std = std(bestPa);
    v.best_pa_names = unique(bestPaName, "stable");
    v.ratio_min = min(bestPa ./ baseCost);
    v.ratio_max = max(bestPa ./ baseCost);
    v.ratio_mean = mean(bestPa ./ baseCost);
    v.orders_where_pa_wins = sum(bestPa < baseCost);
    v.orders = numel(seedsHere);
    % safety side: does the ordering on silent misses move?
    v.baseline_misses = unique(baseRows.silent_misses)';
    v.pa_misses_min = min(paRows.silent_misses);
    v.pa_misses_max = max(paRows.silent_misses);
    if isempty(verdicts), verdicts = v; else, verdicts(end+1) = v; end %#ok<AGROW>
end
summary.verdicts = verdicts;

% (3) Cheapest controller overall, per configuration per seed -- the ranking
%     question rather than the pairwise one.
winners = struct([]);
for c = 1:numel(configurations)
    sub = all(all.configuration == configurations(c), :);
    seedsHere = unique(sub.seed, "stable");
    names = strings(numel(seedsHere), 1);
    for i = 1:numel(seedsHere)
        s2 = sub(sub.seed == seedsHere(i), :);
        [~, j] = min(s2.elapsed_time);
        names(i) = s2.controller(j);
    end
    w = struct();
    w.configuration = configurations(c);
    [u, ~, ic] = unique(names);
    w.winners = u';
    w.counts = accumarray(ic, 1)';
    if isempty(winners), winners = w; else, winners(end+1) = w; end %#ok<AGROW>
end
summary.cheapest_controller = winners;

summary.claim_boundary = "Only the station ORDER changes. The evidence, the " + ...
    "monitors, the thresholds and the controller family are the published " + ...
    "ones. Constant-speed controllers ignore the station, so their aggregates " + ...
    "cannot move with the order; the sweep measures that and bounds the " + ...
    "perception-aware family's spread. It is not an external-validity result.";

writeJsonLocal(fullfile(resultsDir, options.Stem + ".json"), summary);
fprintf("[perm] %d orders, %d model rows, %d oracle mismatches, %.1f s\n", ...
    numel(seeds), totalRows, totalMismatches, toc(wall));
for c = 1:numel(verdicts)
    fprintf("[perm] %-20s baseline %.2f  best PA %.2f-%.2f  ratio %.3f-%.3f  PA wins %d/%d\n", ...
        verdicts(c).configuration, verdicts(c).baseline_cost_min, ...
        verdicts(c).best_pa_cost_min, verdicts(c).best_pa_cost_max, ...
        verdicts(c).ratio_min, verdicts(c).ratio_max, ...
        verdicts(c).orders_where_pa_wins, verdicts(c).orders);
end
closeQuiet("perception_speed");
end

% ------------------------------------------------------------------------
function value = fileSha256Local(path)
fid = fopen(path, "r");
if fid < 0, error("Cannot read %s", path); end
cleanup = onCleanup(@() fclose(fid)); %#ok<NASGU>
bytes = fread(fid, Inf, "*uint8");
md = java.security.MessageDigest.getInstance("SHA-256");
md.update(bytes);
digest = typecast(md.digest(), "uint8");
value = lower(string(reshape(dec2hex(digest, 2).', 1, [])));
end

function writeJsonLocal(path, value)
text = jsonencode(value, "PrettyPrint", true);
fid = fopen(path, "w", "n", "UTF-8");
if fid < 0, error("Cannot write %s", path); end
cleanup = onCleanup(@() fclose(fid)); %#ok<NASGU>
fwrite(fid, text, "char");
end

function closeQuiet(model)
if bdIsLoaded(model), close_system(model, 0); end
end
