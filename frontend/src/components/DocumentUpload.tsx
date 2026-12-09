'use client';

import { useState, useCallback } from 'react';
import { useDropzone } from 'react-dropzone';
import { Upload } from 'lucide-react';

const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const ALLOWED_TYPES = new Set(['application/pdf', 'text/plain']);

interface DocumentUploadProps {
  onUpload: (file: File) => Promise<void>;
}

export default function DocumentUpload({ onUpload }: DocumentUploadProps) {
  const [isUploading, setIsUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onDrop = useCallback(
    async (acceptedFiles: File[]) => {
      const file = acceptedFiles[0];
      if (!file) return;

      const normalizedType = (file.type || '').split(';')[0].trim().toLowerCase();
      const lowerName = file.name.toLowerCase();
      const extensionOk =
        lowerName.endsWith('.pdf') || lowerName.endsWith('.txt');
      const typeOk = ALLOWED_TYPES.has(normalizedType);

      if (!typeOk && !extensionOk) {
        setError('Unsupported file type. Please upload a PDF or text file.');
        return;
      }
      if (normalizedType && !typeOk) {
        setError('Unsupported file type. Please upload a PDF or text file.');
        return;
      }
      if (file.size > MAX_UPLOAD_BYTES) {
        setError('File size must be less than 10 MB.');
        return;
      }
      if (file.size === 0) {
        setError('Empty files are not allowed.');
        return;
      }

      try {
        setIsUploading(true);
        setError(null);
        await onUpload(file);
      } catch (err) {
        const message =
          err instanceof Error ? err.message : 'Failed to upload document. Please try again.';
        setError(message);
      } finally {
        setIsUploading(false);
      }
    },
    [onUpload]
  );

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: {
      'application/pdf': ['.pdf'],
      'text/plain': ['.txt'],
    },
    maxFiles: 1,
    disabled: isUploading,
  });

  return (
    <div className="w-full max-w-2xl mx-auto">
      <div
        {...getRootProps()}
        className={`border-2 border-dashed rounded-lg p-8 text-center cursor-pointer transition-colors
          ${isDragActive ? 'border-blue-500 bg-blue-50' : 'border-gray-300 hover:border-blue-500'}
          ${isUploading ? 'opacity-50 cursor-not-allowed' : ''}`}
      >
        <input {...getInputProps()} />
        <Upload className="h-12 w-12 mx-auto mb-4 text-gray-400" />
        {isUploading ? (
          <p className="text-gray-600">Uploading and extracting text…</p>
        ) : isDragActive ? (
          <p className="text-blue-600">Drop the file here</p>
        ) : (
          <div>
            <p className="text-gray-600 mb-2">
              Drag and drop your document here, or click to select
            </p>
            <p className="text-sm text-gray-500">
              Supported formats: PDF and text files (max 10 MB)
            </p>
          </div>
        )}
      </div>
      {error && (
        <div className="mt-4 p-4 bg-red-50 text-red-700 rounded-lg" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}
