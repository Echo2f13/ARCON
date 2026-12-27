@rem Rebuilds web\orb.js after changing anything in web\src
@node "%~dp0..\brain\node_modules\esbuild\bin\esbuild" "%~dp0src\main.ts" --bundle --format=esm --target=chrome120 --outfile="%~dp0orb.js"
