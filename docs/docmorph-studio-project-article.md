# DocMorph Studio: Building a Document Conversion and Visual-Fidelity Workspace

**Project:** DocMorph Studio  
**Live interface preview:** https://docmorph-studio.vercel.app/  
**Source code:** https://github.com/phemiz/docmorph-studio  
**Project owner/developer:** Femi Adebayo

## The problem

Moving a document from one format to another can change more than its file extension. Fonts, spacing, colours, tables, page backgrounds and other layout details may shift during conversion. Scanned documents add another challenge because their text may not be selectable.

DocMorph Studio was created to bring document conversion and visual inspection into one workspace, with attention to the appearance and structure of the converted file.

## What DocMorph Studio is

DocMorph Studio is a desktop-first, bidirectional document-conversion and visual-fidelity inspection application. Its architecture combines a React and TypeScript interface with a Python FastAPI processing engine. The desktop launcher uses PyWebView.

The project includes three conversion profiles:

- **Exact Replica** – aims to retain the source document's visual appearance.
- **Editable Flow** – focuses on producing content that is easier to edit in the target format.
- **OCR Scan** – uses RapidOCR for scanned documents and image-based pages.

Conversion results depend on the source format, available processing tools and the content of each file. Visual fidelity is a goal to measure and improve, not a guarantee that every document will convert perfectly.

## Features implemented in the project

### 1. Broad document-format support

The project defines input support for formats including PDF, DOC/DOCX, ODT, RTF, HTML, Markdown, TXT, CSV, JSON, XML, logs, PowerPoint formats, spreadsheets, EPUB, common image formats, SVG, PSD and selected CorelDRAW formats.

Output formats include PDF, DOCX, ODT, RTF, HTML, Markdown, TXT, PowerPoint, PSD, SVG and CDR. The available conversion paths vary by source and target format; some specialist formats require their associated desktop software.

### 2. Style and layout inspection

The processing workflow is designed to inspect document properties such as font families, font sizes, text styling, colours, table shading and page backgrounds. The interface provides precision controls for selected conversion options, including font and colour overrides, page ranges and OCR settings.

### 3. Side-by-side visual inspection

The Studio Inspector and preview workspace are designed to help compare the original and converted document. The project includes an overlay comparison control and a visual-fidelity score to make layout differences easier to review.

### 4. Batch processing and history

The codebase includes a batch queue workspace, ZIP export flow and a history workspace. These are intended to make repeated document work easier to organise.

### 5. Desktop application structure

The repository includes a PyWebView launcher, Windows packaging specifications and an installer build script. These provide the foundation for packaging the application for Windows. The repository documents how to build the installer and portable executable; this article does not claim that downloadable release binaries are currently published.

## Technology behind the project

- **Frontend:** React, TypeScript, Vite and Tailwind CSS
- **Backend:** Python and FastAPI
- **Document processing:** PyMuPDF and supporting conversion libraries
- **OCR:** RapidOCR
- **Desktop integration:** PyWebView and PyInstaller
- **Quality checks:** pytest, frontend linting and production build workflow

## Deployment status and an important note

A public interface preview is available at [docmorph-studio.vercel.app](https://docmorph-studio.vercel.app/). At the time this article was prepared, that hosted interface displayed **Engine Offline**, and its same-origin `/api/health` endpoint returned HTTP 404.

This means the Vercel deployment currently demonstrates the user interface, but the public hosted conversion engine is not connected and should not be described as a fully working online conversion service. The repository contains local development instructions and a Dockerfile for a combined frontend/API deployment. A working public backend deployment and end-to-end verification are still needed before promoting online conversion as available.

## What I learned from building it

DocMorph Studio brings together several areas of software development: frontend interaction design, API integration, file processing, document rendering, OCR, desktop packaging and automated testing.

It also highlights an important lesson in shipping software: a deployed interface is not the same as a fully operational product. The frontend, backend, file storage and processing workflow must all be connected and tested together.

## Try the project and inspect the code

- **Live interface preview:** https://docmorph-studio.vercel.app/
- **GitHub repository:** https://github.com/phemiz/docmorph-studio

DocMorph Studio is an ongoing engineering project focused on making document conversion and visual review more deliberate, understandable and useful.
