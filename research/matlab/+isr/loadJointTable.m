function [joint, info] = loadJointTable(csvPath, componentsPath)
%LOADJOINTTABLE Load scores and join the physical metric tuple by UID/condition.
%   The join is one-to-one on (uid,condition).  lap_var, rms_contrast and
%   clip_frac are therefore the measured tuple that produced each q_image,
%   rather than a synthetic inverse or independently sampled quality value.

arguments
    csvPath (1,1) string = ""
    componentsPath (1,1) string = ""
end

packageDir = fileparts(mfilename("fullpath"));
matlabDir = fileparts(packageDir);
workspaceRoot = fileparts(matlabDir);
if strlength(csvPath) == 0
    csvPath = fullfile(workspaceRoot, "_analysis_and_design", "results", "joint_table.csv");
end
if strlength(componentsPath) == 0
    componentsPath = fullfile(fileparts(csvPath), "components_1000.csv");
end
if ~isfile(csvPath)
    error("isr:loadJointTable:MissingFile", "joint_table.csv not found: %s", csvPath);
end
if ~isfile(componentsPath)
    error("isr:loadJointTable:MissingComponents", ...
        "components_1000.csv not found: %s", componentsPath);
end

joint = readtable(csvPath, "TextType", "string", "VariableNamingRule", "preserve");
required = ["uid", "image", "label", "condition", "q_image", "damage_score"];
missing = setdiff(required, string(joint.Properties.VariableNames));
if ~isempty(missing)
    error("isr:loadJointTable:MissingColumns", "Missing columns: %s", strjoin(missing, ", "));
end

joint.uid = string(joint.uid);
joint.image = string(joint.image);
joint.condition = string(joint.condition);
joint.label = double(joint.label);
joint.q_image = double(joint.q_image);
joint.damage_score = double(joint.damage_score);

components = readtable(componentsPath, "TextType", "string", ...
    "VariableNamingRule", "preserve");
componentRequired = ["uid", "condition", "lap_var", "rms_contrast", ...
    "clip_frac", "q_image_recomputed"];
componentMissing = setdiff(componentRequired, string(components.Properties.VariableNames));
if ~isempty(componentMissing)
    error("isr:loadJointTable:MissingComponentColumns", ...
        "Missing component columns: %s", strjoin(componentMissing, ", "));
end
components = components(:, cellstr(componentRequired));
components.uid = string(components.uid);
components.condition = string(components.condition);
componentKey = components.uid + "|" + components.condition;
jointKey = joint.uid + "|" + joint.condition;
if numel(unique(componentKey)) ~= height(components) || ...
        numel(unique(jointKey)) ~= height(joint)
    error("isr:loadJointTable:NonUniqueJoinKey", ...
        "uid+condition must be unique in both source tables.");
end
joint.source_row_index = (1:height(joint))';
joint = innerjoin(joint, components, 'Keys', {'uid', 'condition'});
joint = sortrows(joint, "source_row_index");
joint.source_row_index = [];
if height(joint) ~= numel(jointKey)
    error("isr:loadJointTable:IncompleteJoin", ...
        "uid+condition join lost rows (%d of %d retained).", height(joint), numel(jointKey));
end
joint.lap_var = double(joint.lap_var);
joint.rms_contrast = double(joint.rms_contrast);
joint.clip_frac = double(joint.clip_frac);
joint.q_image_recomputed = double(joint.q_image_recomputed);

if any(~ismember(joint.label, [0 1]))
    error("isr:loadJointTable:InvalidLabel", "label must contain only 0 and 1.");
end
if any(~isfinite(joint.q_image) | joint.q_image < 0 | joint.q_image > 1)
    error("isr:loadJointTable:InvalidQuality", "q_image must be finite and in [0,1].");
end
if any(~isfinite(joint.damage_score) | joint.damage_score < 0 | joint.damage_score > 1)
    error("isr:loadJointTable:InvalidScore", "damage_score must be finite and in [0,1].");
end
if any(~isfinite(joint.lap_var) | joint.lap_var < 0) || ...
        any(~isfinite(joint.rms_contrast) | joint.rms_contrast < 0) || ...
        any(~isfinite(joint.clip_frac) | joint.clip_frac < 0)
    error("isr:loadJointTable:InvalidComponents", ...
        "Joined V, C and clip fraction must be finite and nonnegative.");
end

info = struct( ...
    "path", char(csvPath), ...
    "componentsPath", char(componentsPath), ...
    "joinKeys", "uid+condition", ...
    "joinComplete", true, ...
    "rows", height(joint), ...
    "patches", numel(unique(joint.uid)), ...
    "conditions", numel(unique(joint.condition)), ...
    "cleanRows", sum(joint.condition == "clean"), ...
    "degradedRows", sum(joint.condition ~= "clean"), ...
    "maxStoredVsRecomputedQ", max(abs(joint.q_image-joint.q_image_recomputed)));
end
