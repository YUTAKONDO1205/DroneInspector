function outputs = exportStateflowDiagram(outputDir, fontSize, resolution)
%EXPORTSTATEFLOWDIAGRAM Print the executed Stateflow supervisor chart.
%   The chart is printed from models/inspection_sf.slx -- the same file that
%   produced the equivalence replay, the store-and-forward sweep and the
%   deployment replay -- without simulating it.
%
%   fontSize = 0 (default) prints the chart exactly as stored: every guard and
%   every transition action verbatim.  That export is faithful but roughly
%   1,800 x 2,750 px of dense action text, so at IEEE single-column width the
%   labels are unreadable.
%
%   fontSize > 0 prints a *print variant*, following the same convention this
%   package already uses for exportDiagrams.m:
%     * transition ACTIONS are hidden; the bracketed GUARD is kept verbatim
%     * label font is enlarged
%     * state names, state count, junction, transition set, execution order
%       and block positions are the model's own and are NOT changed
%   All edits are made in memory and discarded with close_system(mdl, 0), so
%   models/inspection_sf.slx is not rewritten.  The SHA-256 of the .slx before
%   and after this function is identical and is returned for checking.

arguments
    outputDir (1,1) string = ""
    fontSize (1,1) double {mustBeNonnegative} = 0
    resolution (1,1) double {mustBeInteger, mustBePositive} = 600
end

matlabDir = fileparts(mfilename("fullpath"));
if strlength(outputDir) == 0
    if fontSize > 0
        outputDir = fullfile(matlabDir, "diagrams", "print");
    else
        outputDir = fullfile(matlabDir, "diagrams");
    end
end
if ~isfolder(outputDir), mkdir(outputDir); end

modelPath = fullfile(matlabDir, "models", "inspection_sf.slx");
if ~isfile(modelPath)
    buildStateflowSupervisor(modelPath);
end
hashBefore = fileSha256Local(modelPath);

if bdIsLoaded("inspection_sf"), close_system("inspection_sf", 0); end
load_system(modelPath);
cleanup = onCleanup(@() closeQuiet("inspection_sf")); %#ok<NASGU>

chartPath = "inspection_sf/05 Stateflow Supervisor";
root = sfroot;
chart = root.find("-isa", "Stateflow.Chart", "Path", char(chartPath));
if isempty(chart)
    error("isr:exportStateflowDiagram:NoChart", "Chart not found: %s", chartPath);
end
chart = chart(1);

states = chart.find("-isa", "Stateflow.State");
transitions = chart.find("-isa", "Stateflow.Transition");
junctions = chart.find("-isa", "Stateflow.Junction");

if fontSize > 0
    for k = 1:numel(transitions)
        transitions(k).LabelString = guardOnly(transitions(k).LabelString);
        transitions(k).FontSize = fontSize;
    end
    for k = 1:numel(states)
        states(k).LabelString = stateNameOnly(states(k).LabelString);
        states(k).FontSize = fontSize;
    end
end

stem = "stateflow_supervisor";
pngPath = fullfile(outputDir, stem + ".png");
pdfPath = fullfile(outputDir, stem + ".pdf");
print("-s" + chartPath, "-dpng", "-r" + string(resolution), char(pngPath));
print("-s" + chartPath, "-dpdf", "-painters", char(pdfPath));

close_system("inspection_sf", 0);
hashAfter = fileSha256Local(modelPath);
if hashBefore ~= hashAfter
    error("isr:exportStateflowDiagram:ModelRewritten", ...
        "inspection_sf.slx changed on disk during export.");
end

info = imfinfo(char(pngPath));
outputs = struct( ...
    "model", string(modelPath), ...
    "model_sha256_before", hashBefore, ...
    "model_sha256_after", hashAfter, ...
    "model_unchanged", hashBefore == hashAfter, ...
    "chart", chartPath, ...
    "variant", string(ternary(fontSize > 0, "print", "faithful")), ...
    "states", numel(states), ...
    "transitions", numel(transitions), ...
    "junctions", numel(junctions), ...
    "png", string(pngPath), ...
    "pdf", string(pdfPath), ...
    "width_px", info.Width, ...
    "height_px", info.Height, ...
    "aspect_w_over_h", info.Width / info.Height, ...
    "resolution_dpi", resolution);
fprintf("[diagram] %s variant: %s (%dx%d px, aspect %.2f) model unchanged: %d\n", ...
    outputs.variant, pngPath, info.Width, info.Height, ...
    outputs.aspect_w_over_h, outputs.model_unchanged);
end

% ------------------------------------------------------------------------
function label = guardOnly(label)
%GUARDONLY Keep the bracketed guard, drop the braced action.
label = char(label);
openBrace = strfind(label, "{");
if ~isempty(openBrace)
    label = strtrim(label(1:openBrace(1)-1));
end
end

function label = stateNameOnly(label)
%STATENAMEONLY Keep the first line, which is the state name.
label = char(label);
lines = strsplit(label, newline);
label = strtrim(lines{1});
end

function out = ternary(condition, a, b)
if condition, out = a; else, out = b; end
end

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

function closeQuiet(model)
if bdIsLoaded(model), close_system(model, 0); end
end
