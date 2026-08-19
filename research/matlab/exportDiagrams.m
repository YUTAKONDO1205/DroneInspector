function manifest = exportDiagrams(modelPath, outputDir, fontSize)
%EXPORTDIAGRAMS Export the MIL architecture and equation circuits at 600 dpi.
%
%   fontSize == 0 (default) is the faithful export: real block names, the
%   model's own 10 pt labels, nothing rewritten.  That is what
%   matlab/diagrams holds.
%
%   fontSize > 0 produces the PRINT variant used by the paper figures.  The
%   circuits are wide (3.5:1 and 2:1), so at an IEEE one-column width of 215 pt
%   the default labels land at roughly 2 pt of cap height and are unreadable.
%   The print variant therefore (a) enlarges the label font and (b) abbreviates
%   or hides the block names that then collide -- see applyPrintLabels, which
%   substitutes the same symbols the manuscript uses in Eq. (1)/(2).
%
%   In both variants the block POSITIONS, wiring, parameters and topology are
%   untouched; only displayed label strings and glyph sizes differ.
%
%   Every change is made in memory only.  close_system(mdl, 0) discards it, so
%   models/inspection_mil.slx on disk -- and therefore the model SHA-256
%   recorded in results/fault_summary.json -- is NOT modified by this function.

arguments
    modelPath (1,1) string = ""
    outputDir (1,1) string = ""
    fontSize (1,1) double = 0
end

matlabDir = fileparts(mfilename("fullpath"));
if strlength(modelPath) == 0
    modelPath = fullfile(matlabDir, "models", "inspection_mil.slx");
end
if strlength(outputDir) == 0
    outputDir = fullfile(matlabDir, "diagrams");
end
if ~isfile(modelPath), buildInspectionMIL(modelPath); end
if ~isfolder(outputDir), mkdir(outputDir); end

mdl = "inspection_mil";
if bdIsLoaded(mdl), close_system(mdl, 0); end
load_system(modelPath);
systems = [ ...
    "inspection_mil", ...
    "inspection_mil/02 q_image Circuit", ...
    "inspection_mil/03 Decision-Margin Monitor"];
baseNames = ["inspection_mil_architecture", "q_image_circuit", "decision_margin_circuit"];
descriptions = [ ...
    "Top-level CSV replay to records and communication MIL architecture", ...
    "Equation (1) q_image arithmetic circuit", ...
    "Decision-margin primary comparator and fixed-boundary legacy output"];

items = repmat(struct("name", "", "description", "", "png", "", ...
    "pdf", "", "pngBytes", 0, "pdfBytes", 0, "dpi", 600), numel(systems), 1);
for k = 1:numel(systems)
    open_system(systems(k));
    if fontSize > 0
        applyPrintLabels(systems(k));
        applyFontSize(systems(k), fontSize);
    end
    set_param(systems(k), "ZoomFactor", "FitSystem");
    pngPath = fullfile(outputDir, baseNames(k) + ".png");
    pdfPath = fullfile(outputDir, baseNames(k) + ".pdf");
    print("-s" + systems(k), "-dpng", "-r600", pngPath);
    print("-s" + systems(k), "-dpdf", "-bestfit", pdfPath);
    assert(isfile(pngPath) && dir(pngPath).bytes > 0, "PNG export failed: %s", pngPath);
    assert(isfile(pdfPath) && dir(pdfPath).bytes > 0, "PDF export failed: %s", pdfPath);
    items(k) = struct("name", baseNames(k), "description", descriptions(k), ...
        "png", string(pngPath), "pdf", string(pdfPath), ...
        "pngBytes", dir(pngPath).bytes, "pdfBytes", dir(pdfPath).bytes, "dpi", 600);
end
close_system(mdl, 0);

manifest = struct("schemaVersion", "1.1", ...
    "generatedUtc", char(datetime("now", "TimeZone", "UTC", ...
        "Format", "yyyy-MM-dd'T'HH:mm:ss'Z'")), ...
    "sourceModel", char(modelPath), ...
    "implementation", "Simulink dataflow plus deterministic MATLAB Function blocks; not Stateflow", ...
    "exportFontSize", fontSize, ...
    "fontNote", "Font size applied in memory for print legibility; block positions and the on-disk model are unchanged", ...
    "items", items);
writeJson(fullfile(outputDir, "diagram_manifest.json"), manifest);
fprintf("[diagrams] exported %d systems to %s\n", numel(items), outputDir);
end

function applyPrintLabels(systemPath)
%APPLYPRINTLABELS Abbreviate block names that collide once the font is enlarged.
%   Block POSITIONS are laid out for the default 10 pt font, so at print font
%   sizes the long descriptive names overrun their neighbours.  Each replacement
%   below is the symbol the manuscript already uses for that signal in Eq. (1)
%   or Eq. (2), so the diagram stays readable against the equations.  Topology,
%   parameters and wiring are untouched -- only the displayed name string.
%   In-memory only; close_system(mdl, 0) discards it.
%
%   Simulink forbids '/' inside a block name (it is the path separator), so the
%   abbreviations avoid slashes.
renames = { ...
    "Laplacian variance V", "V"; ...
    "RMS contrast C",       "C"; ...
    "clip fraction",        "f clip"; ...
    "delta",                "δ"; ...
    "margin min",           "m min"; ...
    "divide Vref",          "Vref"; ...
    "divide Cref",          "Cref"; ...
    "divide Tclip",         "Tclip"; ...
    "sharp clamp",          "clamp V"; ...
    "contrast clamp",       "clamp C"; ...
    "exposure clamp",       "clamp f"; ...
    "geometric product",    "product"; ...
    "score ge delta",       "s ≥ δ"; ...
    "s minus delta",        "s − δ"; ...
    "absolute margin",      "abs"; ...
    "one minus s",          "1 - s"; ...
    "legacy max confidence","legacy max"};

for i = 1:size(renames, 1)
    blk = systemPath + "/" + renames{i, 1};
    try
        set_param(blk, "Name", renames{i, 2});
    catch
        % block not in this subsystem
    end
end

% Blocks whose icon already states the operation: the saturation ramp, the
% product cross, the |u| glyph, the constant value, and the relational operator.
% Their names are pure overlap once the font is enlarged, so the name is hidden
% and the icon carries the meaning.
hidden = [ ...
    "clamp V", "clamp C", "clamp f", "product", "one", "one minus clipped", ...
    "q below threshold", "abs", "legacy reject"];
for i = 1:numel(hidden)
    try
        set_param(systemPath + "/" + hidden(i), "ShowName", "off");
    catch
        % block not in this subsystem
    end
end
end

function applyFontSize(systemPath, fontSize)
%APPLYFONTSIZE Set the label font size on every block and annotation in one system.
%   SearchDepth 1 keeps the change at the level actually being printed.  Blocks
%   that refuse the parameter (some library/masked blocks) are skipped rather
%   than aborting the export.
blocks = find_system(systemPath, "SearchDepth", 1, "LookUnderMasks", "none", ...
    "FollowLinks", "off", "Type", "block");
for i = 1:numel(blocks)
    try
        set_param(blocks{i}, "FontSize", fontSize);
    catch
        % non-fatal: this block does not expose FontSize
    end
end
try
    notes = find_system(systemPath, "SearchDepth", 1, "FindAll", "on", "Type", "annotation");
    for i = 1:numel(notes)
        try
            set_param(notes(i), "FontSize", fontSize);
        catch
        end
    end
catch
end
end

function writeJson(path, value)
text = jsonencode(value, "PrettyPrint", true);
fid = fopen(path, "w", "n", "UTF-8");
if fid < 0, error("isr:exportDiagrams:WriteFailed", "Cannot write %s", path); end
cleanup = onCleanup(@() fclose(fid));
fwrite(fid, text, "char");
end
