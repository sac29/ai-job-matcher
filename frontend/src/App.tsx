import React, { useState, useRef } from "react";
import { 
  Briefcase, 
  Upload, 
  FileText, 
  Sparkles, 
  MapPin, 
  DollarSign, 
  CheckCircle, 
  AlertCircle, 
  ExternalLink,
  RefreshCw,
  Info
} from "lucide-react";

interface JobMatch {
  job_id: string;
  title: string;
  company: string;
  location: string;
  remote: string;
  salary_range: string | null;
  skills_required: string[];
  apply_url: string | null;
  match_score: number;
  reasoning: string;
  highlighted_bullet: string;
}

export default function App() {
  const [resumeText, setResumeText] = useState<string>("");
  const [resumeFile, setResumeFile] = useState<File | null>(null);
  const [inputType, setInputType] = useState<"file" | "text">("file");
  const [isMatching, setIsMatching] = useState<boolean>(false);
  const [statusMessage, setStatusMessage] = useState<string>("");
  const [matches, setMatches] = useState<JobMatch[]>([]);
  const [error, setError] = useState<string | null>(null);
  
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [dragActive, setDragActive] = useState<boolean>(false);

  const handleDrag = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.type === "dragenter" || e.type === "dragover") {
      setDragActive(true);
    } else if (e.type === "dragleave") {
      setDragActive(false);
    }
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragActive(false);
    
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      const file = e.dataTransfer.files[0];
        if (file.type === "application/pdf" || file.name.toLowerCase().endsWith('.docx') || file.name.toLowerCase().endsWith('.txt') || file.name.toLowerCase().endsWith('.md')) {
          setResumeFile(file);
          setError(null);
        } else {
          setError("Only PDF, DOCX, TXT, or MD files are supported.");
        }
    }
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files[0]) {
      const file = e.target.files[0];
      if (file.type === "application/pdf" || file.name.toLowerCase().endsWith('.docx') || file.name.toLowerCase().endsWith('.txt') || file.name.toLowerCase().endsWith('.md')) {
          setResumeFile(file);
          setError(null);
        } else {
          setError("Only PDF, DOCX, TXT, or MD files are supported.");
        }
    }
  };

  const triggerFileSelect = () => {
    fileInputRef.current?.click();
  };

  const clearForm = () => {
    setResumeFile(null);
    setResumeText("");
    setMatches([]);
    setError(null);
    setStatusMessage("");
    setIsMatching(false);
  };

  const startMatching = async (e: React.FormEvent) => {
    e.preventDefault();
    
    if (inputType === "file" && !resumeFile) {
      setError("Please upload a resume file (PDF, DOCX, TXT, MD).");
      return;
    }
    if (inputType === "text" && !resumeText.trim()) {
      setError("Please paste your resume text.");
      return;
    }

    setIsMatching(true);
    setError(null);
    setMatches([]);
    setStatusMessage("Initializing matching stream...");

    const formData = new FormData();
    if (inputType === "file" && resumeFile) {
      formData.append("file", resumeFile);
    } else {
      formData.append("text", resumeText);
    }

    try {
      // Fetch response using streaming body reader (handles HTTP POST SSE)
      const response = await fetch("/api/match", {
        method: "POST",
        body: formData,
      });

      if (!response.ok) {
        const errText = await response.text();
        throw new Error(errText || "Match request failed.");
      }

      const reader = response.body?.getReader();
      const decoder = new TextDecoder();
      if (!reader) {
        throw new Error("Failed to initialize response stream reader.");
      }

      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        let boundary = buffer.indexOf("\n\n");

        while (boundary !== -1) {
          const eventBlock = buffer.substring(0, boundary);
          buffer = buffer.substring(boundary + 2);

          const lines = eventBlock.split("\n");
          let eventName = "";
          let eventData = "";

          for (const line of lines) {
            if (line.startsWith("event: ")) {
              eventName = line.substring(7).trim();
            } else if (line.startsWith("data: ")) {
              eventData = line.substring(6).trim();
            }
          }

          if (eventName && eventData) {
            try {
              const data = JSON.parse(eventData);
              if (eventName === "status") {
                setStatusMessage(data.message);
              } else if (eventName === "match") {
                setMatches((prev) => {
                  if (prev.some((m) => m.job_id === data.job_id)) return prev;
                  const newMatches = [...prev, data];
                  return newMatches.sort((a, b) => b.match_score - a.match_score);
                });
              } else if (eventName === "error") {
                setError(data.message);
                setIsMatching(false);
              } else if (eventName === "complete") {
                setIsMatching(false);
              }
            } catch (err) {
              console.error("Error parsing SSE event details:", err);
            }
          }
          boundary = buffer.indexOf("\n\n");
        }
      }
    } catch (err: any) {
      console.error(err);
      setError(err.message || "A connection error occurred during analysis.");
      setIsMatching(false);
    }
  };

  const ScoreCircle = ({ score }: { score: number }) => {
    const radius = 22;
    const circumference = 2 * Math.PI * radius;
    const strokeDashoffset = circumference - (score / 100) * circumference;
    
    let color = "stroke-teal-400";
    if (score < 50) color = "stroke-rose-500";
    else if (score < 75) color = "stroke-amber-400";

    return (
      <div className="relative flex items-center justify-center w-14 h-14 shrink-0">
        <svg className="w-full h-full transform -rotate-90">
          <circle 
            cx="28" 
            cy="28" 
            r={radius} 
            className="stroke-gray-800" 
            strokeWidth="3.5" 
            fill="transparent" 
          />
          <circle 
            cx="28" 
            cy="28" 
            r={radius} 
            className={color} 
            strokeWidth="3.5" 
            fill="transparent"
            strokeDasharray={circumference} 
            strokeDashoffset={strokeDashoffset} 
            strokeLinecap="round"
            style={{ transition: 'stroke-dashoffset 0.8s ease-in-out' }}
          />
        </svg>
        <span className="absolute text-xs font-semibold text-white">{score}%</span>
      </div>
    );
  };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      {/* Header */}
      <header className="border-b border-slate-900 bg-slate-950/80 backdrop-blur-md sticky top-0 z-50">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between">
          <div className="flex items-center space-x-3">
            <div className="bg-gradient-to-tr from-sky-500 to-teal-400 p-2 rounded-xl shadow-lg shadow-teal-500/10">
              <Sparkles className="h-6 w-6 text-slate-950" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-white flex items-center">
                Arya <span className="text-teal-400 ml-1.5 font-medium text-xs bg-teal-400/10 px-2 py-0.5 rounded-full">Smart Matcher</span>
              </h1>
              <p className="text-xs text-slate-400">Mentoria Candidate Evaluation Assessment</p>
            </div>
          </div>
          <div className="text-slate-500 text-xs font-mono">
            Environment: Local Compose
          </div>
        </div>
      </header>

      {/* Main Content Area */}
      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-8 flex flex-col md:flex-row gap-8">
        
        {/* Left column: Controls */}
        <div className="w-full md:w-5/12 space-y-6">
          <div className="glass-panel p-6 rounded-2xl shadow-xl">
            <h2 className="text-xl font-bold text-white mb-1.5 flex items-center">
              Candidate Resume
            </h2>
            <p className="text-sm text-slate-400 mb-6">
              Upload a resume file (PDF, DOCX, TXT, MD) or copy-paste candidate profile text to find matching roles.
            </p>

            {/* Toggle Input Type */}
            <div className="grid grid-cols-2 p-1 bg-slate-900/80 rounded-xl mb-6 border border-slate-800">
              <button
                type="button"
                onClick={() => setInputType("file")}
                className={`py-2 text-sm font-medium rounded-lg transition-all ${
                  inputType === "file" 
                    ? "bg-slate-800 text-white shadow" 
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Upload File
              </button>
              <button
                type="button"
                onClick={() => setInputType("text")}
                className={`py-2 text-sm font-medium rounded-lg transition-all ${
                  inputType === "text" 
                    ? "bg-slate-800 text-white shadow" 
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Paste Text
              </button>
            </div>

            <form onSubmit={startMatching} className="space-y-6">
              {/* PDF Upload Mode */}
              {inputType === "file" && (
                <div
                  onDragEnter={handleDrag}
                  onDragOver={handleDrag}
                  onDragLeave={handleDrag}
                  onDrop={handleDrop}
                  onClick={triggerFileSelect}
                  className={`border-2 border-dashed rounded-xl p-8 flex flex-col items-center justify-center cursor-pointer transition-all ${
                    dragActive
                      ? "border-sky-500 bg-sky-500/5"
                      : resumeFile
                      ? "border-teal-500/50 bg-teal-500/5"
                      : "border-slate-800 hover:border-slate-700 hover:bg-slate-900/20"
                  }`}
                >
                  <input
                    type="file"
                    ref={fileInputRef}
                    onChange={handleFileChange}
                    className="hidden"
                    accept=".pdf,.docx,.txt,.md"
                  />
                  {resumeFile ? (
                    <div className="text-center space-y-3">
                      <div className="bg-teal-500/10 p-3 rounded-full inline-block">
                        <FileText className="h-8 w-8 text-teal-400" />
                      </div>
                      <div>
                        <p className="text-sm font-semibold text-white max-w-xs truncate mx-auto">
                          {resumeFile.name}
                        </p>
                        <p className="text-xs text-slate-400 mt-1">
                          {(resumeFile.size / 1024).toFixed(1)} KB
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setResumeFile(null);
                        }}
                        className="text-xs font-semibold text-red-400 hover:underline"
                      >
                        Remove file
                      </button>
                    </div>
                  ) : (
                    <div className="text-center space-y-3">
                      <div className="bg-slate-900 p-3 rounded-full inline-block border border-slate-800">
                        <Upload className="h-8 w-8 text-slate-400" />
                      </div>
                      <div>
                        <p className="text-sm font-semibold text-white">
                          Drag and drop resume here
                        </p>
                        <p className="text-xs text-slate-500 mt-1">
                          Supported formats: PDF, DOCX, TXT, MD up to 10MB
                        </p>
                      </div>
                      <span className="text-xs inline-block text-slate-400 bg-slate-900 border border-slate-800 px-3 py-1.5 rounded-lg font-medium hover:bg-slate-800">
                        Browse Files
                      </span>
                    </div>
                  )}
                </div>
              )}

              {/* Paste Text Mode */}
              {inputType === "text" && (
                <div className="space-y-1">
                  <textarea
                    rows={8}
                    value={resumeText}
                    onChange={(e) => setResumeText(e.target.value)}
                    placeholder="Paste resume text copy directly here (e.g. Work History, Technical Skills, Education)..."
                    className="glass-input w-full p-4 rounded-xl text-sm text-slate-200 placeholder-slate-600 focus:ring-1 focus:ring-teal-400"
                  />
                  <div className="text-right text-xs text-slate-600">
                    Character Count: {resumeText.length}
                  </div>
                </div>
              )}

              {/* Error Callout */}
              {error && (
                <div className="bg-rose-500/10 border border-rose-500/20 text-rose-400 px-4 py-3 rounded-xl flex items-start space-x-3 text-sm animate-fade-in-up">
                  <AlertCircle className="h-5 w-5 shrink-0 mt-0.5" />
                  <span>{error}</span>
                </div>
              )}

              {/* Matching Status Indicator */}
              {statusMessage && (
                <div className="bg-sky-500/5 border border-sky-500/15 text-sky-400 px-4 py-3 rounded-xl flex items-center space-x-3 text-sm animate-fade-in-up">
                  <RefreshCw className={`h-4 w-4 shrink-0 ${isMatching ? "animate-spin" : ""}`} />
                  <span className="font-mono text-xs">{statusMessage}</span>
                </div>
              )}

              {/* Action Buttons */}
              <div className="flex items-center space-x-4">
                <button
                  type="submit"
                  disabled={isMatching}
                  className="flex-1 bg-gradient-to-r from-sky-500 to-teal-500 hover:from-sky-400 hover:to-teal-400 text-slate-950 font-bold py-3 px-4 rounded-xl shadow-lg shadow-teal-500/10 disabled:opacity-40 disabled:pointer-events-none transition-all flex items-center justify-center space-x-2"
                >
                  {isMatching ? (
                    <>
                      <RefreshCw className="h-5 w-5 animate-spin" />
                      <span>Matching Candidates...</span>
                    </>
                  ) : (
                    <>
                      <Sparkles className="h-5 w-5 text-slate-950" />
                      <span>Find Matching Jobs</span>
                    </>
                  )}
                </button>
                {(resumeFile || resumeText || matches.length > 0) && (
                  <button
                    type="button"
                    onClick={clearForm}
                    className="bg-slate-900 border border-slate-800 text-slate-400 hover:text-white px-4 py-3 rounded-xl transition-all"
                  >
                    Clear
                  </button>
                )}
              </div>
            </form>
          </div>

          {/* Details / Instructions panel */}
          <div className="bg-slate-900/30 border border-slate-900/80 p-5 rounded-2xl">
            <h3 className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-3 flex items-center">
              <Info className="h-4 w-4 text-teal-500 mr-1.5" /> Core Features Included
            </h3>
            <ul className="text-xs text-slate-500 space-y-2.5">
              <li className="flex items-start">
                <CheckCircle className="h-3.5 w-3.5 text-teal-500/60 mr-2 mt-0.5 shrink-0" />
                <span><strong>pgvector Search</strong>: Runs similarity query to immediately filter out unrelated listings.</span>
              </li>
              <li className="flex items-start">
                <CheckCircle className="h-3.5 w-3.5 text-teal-500/60 mr-2 mt-0.5 shrink-0" />
                <span><strong>Real-time Stream</strong>: Evaluation outputs render sequentially as they complete.</span>
              </li>
              <li className="flex items-start">
                <CheckCircle className="h-3.5 w-3.5 text-teal-500/60 mr-2 mt-0.5 shrink-0" />
                <span><strong>Multi-layer Cache</strong>: Redis cache checks resume hash. pgvector checks semantic overlap (&gt;96%).</span>
              </li>
              <li className="flex items-start">
                <CheckCircle className="h-3.5 w-3.5 text-teal-500/60 mr-2 mt-0.5 shrink-0" />
                <span><strong>Cover Letter Points</strong>: Pulls resume achievements matching job requirements.</span>
              </li>
            </ul>
          </div>
        </div>

        {/* Right column: Results */}
        <div className="w-full md:w-7/12 flex flex-col">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl font-bold text-white flex items-center">
              Top Matches 
              {matches.length > 0 && (
                <span className="ml-2.5 text-xs bg-slate-900 border border-slate-800 text-slate-300 px-2.5 py-1 rounded-full font-medium">
                  {matches.length} matches found
                </span>
              )}
            </h2>
            {isMatching && matches.length === 0 && (
              <span className="text-xs text-sky-400 flex items-center animate-pulse">
                <RefreshCw className="h-3.5 w-3.5 animate-spin mr-1.5" /> Matching...
              </span>
            )}
          </div>

          {matches.length === 0 ? (
            /* Empty State */
            <div className="flex-1 glass-panel rounded-2xl flex flex-col items-center justify-center p-12 text-center border-dashed min-h-[400px]">
              <div className="bg-slate-900/60 p-4 rounded-full border border-slate-850 mb-4 text-slate-600">
                <Briefcase className="h-10 w-10" />
              </div>
              <h3 className="text-lg font-semibold text-slate-300">No Job matches loaded</h3>
              <p className="text-sm text-slate-500 max-w-sm mt-1.5">
                Submit candidate details in the resume panel. The top 5 matching jobs will stream in here with scores and cover letter recommendations.
              </p>
            </div>
          ) : (
            /* Match Card List */
            <div className="space-y-5 flex-1 overflow-y-auto pr-1">
              {matches.map((match, index) => (
                <div
                  key={match.job_id}
                  className="glass-panel p-5 rounded-2xl relative overflow-hidden transition-all duration-300 border hover:border-slate-800 animate-fade-in-up"
                  style={{ animationDelay: `${index * 0.1}s` }}
                >
                  {/* Score badge at top-right */}
                  <div className="absolute top-5 right-5">
                    <ScoreCircle score={match.match_score} />
                  </div>

                  <div className="pr-16 space-y-4">
                    {/* Header Details */}
                    <div>
                      <div className="flex items-center space-x-2">
                        <span className="text-xs font-mono font-bold text-teal-400 uppercase tracking-widest">
                          RANK #{index + 1}
                        </span>
                        {match.remote && (
                          <span className="text-[10px] bg-slate-900 text-slate-400 border border-slate-850 px-2 py-0.5 rounded font-medium capitalize">
                            {match.remote}
                          </span>
                        )}
                      </div>
                      <h3 className="text-lg font-bold text-white mt-1 hover:text-sky-400 transition-colors">
                        {match.title}
                      </h3>
                      <p className="text-sm font-semibold text-slate-300 mt-0.5">
                        {match.company}
                      </p>
                    </div>

                    {/* Metadata chips */}
                    <div className="flex flex-wrap gap-x-4 gap-y-2 text-xs text-slate-400">
                      <div className="flex items-center">
                        <MapPin className="h-3.5 w-3.5 text-slate-500 mr-1" />
                        <span>{match.location}</span>
                      </div>
                      {match.salary_range && (
                        <div className="flex items-center">
                          <DollarSign className="h-3.5 w-3.5 text-slate-500 mr-1" />
                          <span>{match.salary_range}</span>
                        </div>
                      )}
                    </div>

                    {/* Required skills tags */}
                    <div className="flex flex-wrap gap-1.5">
                      {match.skills_required.map((skill) => (
                        <span
                          key={skill}
                          className="text-[11px] bg-slate-900/60 border border-slate-850/80 text-slate-400 px-2 py-0.5 rounded-md"
                        >
                          {skill}
                        </span>
                      ))}
                    </div>

                    {/* Suitability evaluation reason */}
                    <div className="bg-slate-900/40 border border-slate-900 p-3.5 rounded-xl space-y-1">
                      <h4 className="text-xs font-bold text-teal-400 flex items-center">
                        Why this is a match:
                      </h4>
                      <p className="text-xs text-slate-300 leading-relaxed font-medium">
                        {match.reasoning}
                      </p>
                    </div>

                    {/* Cover Letter Highlight Bullet */}
                    <div className="bg-sky-500/5 border border-sky-500/10 p-3.5 rounded-xl space-y-1">
                      <h4 className="text-xs font-bold text-sky-400 flex items-center">
                        Highlight for Cover Letter:
                      </h4>
                      <p className="text-xs text-slate-300 italic leading-relaxed">
                        "{match.highlighted_bullet}"
                      </p>
                    </div>

                    {/* External Link */}
                    {match.apply_url && (
                      <div className="pt-2">
                        <a
                          href={match.apply_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center text-xs font-semibold text-slate-400 hover:text-white hover:underline space-x-1"
                        >
                          <span>Apply on Official Website</span>
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </main>

      {/* Footer */}
      <footer className="border-t border-slate-900 bg-slate-950/40 py-6 text-center text-xs text-slate-600">
        <p>© 2026 Mentoria. All rights reserved. Arya Smart Job Matcher Take-Home Project.</p>
      </footer>
    </div>
  );
}
