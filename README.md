## Inspiration
People usually learn to code with blocks that never become real code, or with a blank Python file. We wanted something in between: a puzzle game where numbers move on conveyor belts, so you can see what your program does.

## What it does
- **Students** join with a code and snap blocks together to move numbers from the input belt to the output belt.
- The **`</>`** button turns the blocks into real Python, and Python back into blocks.
- **DUM-E**, a pixel-art robot, explains each run and kicks the broken block out of the program.
- **AI** gives students hints without answers. It also gives teachers summaries and level drafts.
- **Teachers** create activities, follow each student's progress and answer help requests in a live chat.

## How we built it
- **Django** for the backend and **plain JavaScript** for the game, with no framework.
- **Our own interpreter** runs the blocks in a safe, isolated process, so student code is never run directly.
- **Python code** is turned back into blocks with Python's own parser.
- **The OpenAI API** goes through one service, which checks every reply and removes personal data. If the AI fails, the app uses fixed messages.

## Challenges we ran into
- Making blocks snap together on a free canvas, even when zoomed in or out.
- Keeping the pixel art sharp on every screen.
- Getting AI hints that help without giving the solution.
- Making the sandbox work the same on Windows and Linux.

## Accomplishments that we're proud of
- Students can switch between blocks and real Python at any time, safely.
- The AI helps but never grades.
- DUM-E is drawn entirely in code, with no image files.
- A complete classroom flow, from the join code to the live chat.

## What we learned
Students trust results that are always the same. Good error messages teach. AI works best when it follows clear rules.

## What's next for ClassTrace
Dashboards that show teachers which concepts the class finds hard, more blocks (lists, functions) and a shared library of levels.
