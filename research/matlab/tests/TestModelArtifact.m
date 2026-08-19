classdef TestModelArtifact < matlab.unittest.TestCase
    methods (TestClassSetup)
        function addProjectPath(~)
            testsDir = fileparts(mfilename("fullpath"));
            addpath(fileparts(testsDir));
        end
    end

    methods (Test)
        function modelRegeneratesAndCompiles(testCase)
            tempDir = string(tempname);
            mkdir(tempDir);
            tempCleanup = onCleanup(@() removeTempDir(tempDir));
            modelPath = fullfile(tempDir, "inspection_mil.slx");
            buildInspectionMIL(modelPath);
            testCase.assertTrue(isfile(modelPath));
            cleanup = onCleanup(@() closeIfLoaded("inspection_mil"));
            load_system(modelPath);
            set_param("inspection_mil", "SimulationCommand", "update");
            testCase.verifyEqual(get_param("inspection_mil/01 CSV Replay Input", ...
                "PortDimensions"),'18');
            testCase.verifyEqual(numel(find_system("inspection_mil", ...
                "SearchDepth",1,"BlockType","Outport")),32);
            required = ["02 q_image Circuit", "03 Decision-Margin Monitor", ...
                "04 Fusion OR", "05 Deterministic Supervisor", ...
                "06 Audit Event Review Router", "07 Gilbert-Elliott Link", ...
                "08 Bounded FIFO"];
            for name = required
                testCase.verifyNotEmpty(find_system("inspection_mil", ...
                    "SearchDepth", 1, "Name", name));
            end
            description = string(get_param("inspection_mil", "Description"));
            testCase.verifyThat(description, ...
                matlab.unittest.constraints.ContainsSubstring("not a Stateflow chart"));
            clear tempCleanup
        end

        function modelSmokeSimulation(testCase)
            matlabDir = fileparts(fileparts(mfilename("fullpath")));
            modelPath = fullfile(matlabDir, "models", "inspection_mil.slx");
            testCase.assertTrue(isfile(modelPath));
            cleanup = onCleanup(@() closeIfLoaded("inspection_mil"));
            load_system(modelPath);
            set_param("inspection_mil", "SimulationCommand", "update");
            report=jsondecode(fileread(fullfile(matlabDir,"results","fault_summary.json")));
            testCase.verifyEqual(string(report.execution_engine),"Simulink");
            testCase.verifyEqual(report.model_outport_count,32);
            testCase.verifyEqual(report.stepwise_oracle_mismatches,0);
        end
    end
end

function closeIfLoaded(model)
if bdIsLoaded(model), close_system(model, 0); end
end

function removeTempDir(path)
closeIfLoaded("inspection_mil");
if isfolder(path), rmdir(path,"s"); end
end
