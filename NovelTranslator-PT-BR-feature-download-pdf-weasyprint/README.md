# Advanced Light Novel Translator

This web application provides a simple and powerful way to translate English light novel PDFs into Brazilian Portuguese. It automatically detects chapters, processes them in the background, and delivers a high-quality, readable HTML version.

## Key Features

- **PDF to HTML Translation**: Translates entire PDF light novels into clean, readable HTML files.
- **Automatic Chapter Detection**: Intelligently parses the PDF to find chapters based on font size and formatting, separating them for individual translation.
- **Batch Processing**: Select and translate multiple chapters at once. Large chapters are automatically broken into smaller batches to ensure stability and reliability.
- **Asynchronous Translation**: Uses background threading to handle long translation jobs without timing out, allowing you to monitor the progress in real-time.
- **Robust and Secure**: Implemented with security best practices, including protection against Path Traversal attacks and rate limiting to prevent abuse.
- **High-Quality PDF Export**: Generate a single, book-like PDF from all translated chapters, complete with selectable "Light" and "Dark" themes for a comfortable reading experience.
- **Windows Friendly**: Designed to be easy to set up on Windows, Linux, and macOS.

## Requirements

- Python 3.7+
- A Google Gemini API Key. You can get one from [Google AI Studio](https://aistudio.google.com/app/apikey).
- **For Windows Users**: GTK+ runtime libraries are required for the PDF generation feature. See the installation section for details.

## Setup and Installation

Follow these steps to get the application running on your local machine.

**1. Clone the Repository**
```bash
git clone <repository-url>
cd <repository-folder>
```

**2. Create and Activate Virtual Environment**

First, create and activate a Python virtual environment. This keeps the project's dependencies isolated.

- **On Windows:**
  ```cmd
  python -m venv venv
  .\venv\Scripts\activate
  ```
- **On macOS and Linux:**
  ```bash
  python3 -m venv venv
  source venv/bin/activate
  ```
**Important:** You must activate the virtual environment before proceeding to the next step. You will know it's active by the `(venv)` prefix in your terminal prompt.

**3. Install All Dependencies**

Once the virtual environment is active, install the required Python packages.

- **For macOS and Linux:**
  ```bash
  pip install -r requirements.txt
  ```
- **For Windows:**
  Follow these two steps in order:

  a. **Install Python Packages:**
     ```bash
     pip install -r requirements.txt
     ```
  b. **Install GTK+ for PDF Generation:** The PDF export feature uses WeasyPrint, which requires the GTK+ runtime.

1.  **Download GTK+**: Go to the official GTK downloads page for Windows at [https://www.gtk.org/docs/installations/windows/](https://www.gtk.org/docs/installations/windows/). It is recommended to download the latest `msys2` installer.
2.  **Install and Update**: Follow the installation instructions on the page. After installing, open the `MSYS2 MinGW` terminal (it will be in your Start Menu) and run the following command to get the latest updates:
    ```bash
    pacman -Syu
    ```
3.  **Install GTK3**: In the same `MSYS2 MinGW` terminal, run the following command to install the required GTK3 libraries:
    ```bash
    pacman -S mingw-w64-x86_64-gtk3
    ```
4.  **Add GTK+ to your System's PATH**: This is the most important step. You need to add the GTK+ `bin` folder to your system's PATH environment variable so that Python can find the required `.dll` files.
    -   Find the `bin` directory inside your `msys64` installation folder. The path will be similar to `C:\msys64\mingw64\bin`.
    -   Add this path to your System PATH. You can search for "Edit the system environment variables" in the Start Menu, click on "Environment Variables," find the "Path" variable under "System variables," and add the new path.

After completing these steps, restart your terminal and reactivate your virtual environment to ensure the changes take effect.

## How to Run the Application

**1. Set the Gemini API Key**

You must set your API key as an environment variable.

- **On Windows (Command Prompt):**
  ```cmd
  set GEMINI_API_KEY=YOUR_API_KEY_HERE
  ```
- **On Windows (PowerShell):**
  ```powershell
  $env:GEMINI_API_KEY="YOUR_API_KEY_HERE"
  ```
- **On macOS and Linux:**
  ```bash
  export GEMINI_API_KEY='YOUR_API_KEY_HERE'
  ```
**Important:** Replace `YOUR_API_KEY_HERE` with your actual Gemini API key.

**2. Run the Flask Server**

Start the application by running:
```bash
python app.py
```
You should see output indicating that the server is running on `http://127.0.0.1:5000`.

**3. Open in Browser**

Open your web browser and navigate to:
[http://127.0.0.1:5000](http://127.0.0.1:5000)

## How to Use the Application

1.  **Upload PDF**: On the main page, click "Choose File" to select the English light novel PDF you want to translate. Click "Upload and Process Chapters".
2.  **Select Chapters**: The application will analyze the PDF and display a list of detected chapters. Select the checkboxes for the chapters you wish to translate and click "Translate Selected Chapters".
3.  **Monitor Progress**: A progress page will appear, showing the status of the translation in real-time. For large chapters, you will see the progress of each part. Please keep this page open.
4.  **Download PDF**: Once the translation is complete, you will be redirected to the download page. From here, you can:
    - **Generate a PDF** by choosing a theme (Light or Dark) and clicking "Generate PDF". This will start a background job to create the final file, and your download will begin automatically once it's ready.
